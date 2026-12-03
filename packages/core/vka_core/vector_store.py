"""Bounded, explicit ready generations; no default DB, model, or lifecycle worker.

Search hits are snapshots. Call resolve_hits again immediately before delivering
their content; a search result is not a lasting authorization to disclose text.
"""

import json
import math
import re
import unicodedata
from contextlib import contextmanager
from hashlib import sha256
from importlib.resources import files
from typing import Annotated, Self
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from vka_core.evidence_relations import iter_ordered_declarations

DIMENSION = 1024
MAX_BODY_BYTES = 1024 * 1024
MAX_CHUNKS = 1000
MAX_GENERATIONS = 8
_SHA = re.compile(r"[0-9a-f]{64}\Z")


class VectorError(RuntimeError):
    """Sanitized database, migration, or generation-context failure."""


class TopicPurged(VectorError):
    """A privacy-cleared topic cannot be reopened by ordinary readers/writers."""


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("invalid identifier")
    try:
        if len(value.encode("utf-8")) > 512:
            raise ValueError("identifier exceeds byte limit")
    except UnicodeError:
        raise ValueError("invalid identifier encoding") from None
    return value


def _digest(value: str) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ValueError("invalid SHA-256")
    return value


def _vector(value) -> list[float]:
    if not isinstance(value, list) or len(value) != DIMENSION:
        raise ValueError("vector must have 1024 dimensions")
    if any(type(v) not in (float, int) for v in value):
        raise ValueError("invalid vector component")
    try:
        result = [float(v) for v in value]
        norm = math.hypot(*result)
    except (OverflowError, ValueError):
        raise ValueError("invalid vector component") from None
    if not all(math.isfinite(v) for v in result) or not abs(norm - 1.0) <= 1e-5:
        raise ValueError("vector must be finite and unit length")
    return result


def _literal(vector: list[float]) -> str:
    # This string is always a bound value, never an SQL fragment.
    return "[" + ",".join(repr(v) for v in vector) + "]"


def _canonical(value) -> bytes:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _identity(kind: str, *parts) -> str:
    return sha256(_canonical([kind, *parts])).hexdigest()


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class VectorProfile(_Input):
    profile_id: str
    model_revision: str
    assets_sha256: str
    dimension: int = DIMENSION
    preprocessing: str

    _names = field_validator("profile_id", "model_revision", "preprocessing")(_identifier)
    _hash = field_validator("assets_sha256")(_digest)

    @field_validator("dimension")
    @classmethod
    def dimension_is_fixed(cls, value):
        if value != DIMENSION:
            raise ValueError("profile dimension must be 1024")
        return value


class VectorChunk(_Input):
    key: str
    ordinal: Annotated[int, Field(ge=0, le=2_147_483_647)]
    start: Annotated[int, Field(ge=0, le=250_000)]
    end: Annotated[int, Field(ge=1, le=250_000)]
    text: Annotated[str, Field(min_length=1, max_length=8000)]
    vector: list[float]

    _name = field_validator("key")(_identifier)
    _unit = field_validator("vector", mode="before")(_vector)

    @model_validator(mode="after")
    def valid_span(self) -> Self:
        if self.end <= self.start or self.end - self.start != len(self.text):
            raise ValueError("chunk span does not match text")
        return self


class VectorDocument(_Input):
    source_id: str
    normalized_text: Annotated[str, Field(min_length=1, max_length=250_000)]
    version_sha256: str
    chunker_id: str
    chunks: Annotated[list[VectorChunk], Field(min_length=1, max_length=MAX_CHUNKS)]
    expected_current_sha256: str | None = None

    _names = field_validator("source_id", "chunker_id")(_identifier)
    _hash = field_validator("version_sha256")(_digest)

    @field_validator("expected_current_sha256")
    @classmethod
    def valid_expected_hash(cls, value):
        return None if value is None else _digest(value)

    @model_validator(mode="after")
    def valid_document(self) -> Self:
        text = self.normalized_text
        if (
            not text.strip()
            or "\0" in text
            or "\r" in text
            or text.startswith("\ufeff")
            or unicodedata.normalize("NFC", text) != text
        ):
            raise ValueError("body must be normalized NFC/LF text")
        try:
            encoded = text.encode("utf-8")
        except UnicodeError:
            raise ValueError("invalid body encoding") from None
        if len(encoded) > MAX_BODY_BYTES:
            raise ValueError("body exceeds byte limit")
        if sha256(encoded).hexdigest() != self.version_sha256:
            raise ValueError("body SHA-256 mismatch")
        if len({c.key for c in self.chunks}) != len(self.chunks):
            raise ValueError("duplicate chunk key")
        if len({c.ordinal for c in self.chunks}) != len(self.chunks):
            raise ValueError("duplicate chunk ordinal")
        for chunk in self.chunks:
            if chunk.end > len(text) or text[chunk.start : chunk.end] != chunk.text:
                raise ValueError("chunk quote does not match body span")
        return self


def _batch(profile, documents):
    # Revalidate even model instances: frozen models can contain mutable lists,
    # and model_copy(update=...) deliberately bypasses Pydantic validation.
    profile = VectorProfile.model_validate(
        profile.model_dump() if isinstance(profile, VectorProfile) else profile
    )
    if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_CHUNKS:
        raise ValueError("invalid document batch size")
    validated = []
    sources = set()
    count = body_bytes = 0
    for document in documents:
        document = VectorDocument.model_validate(
            document.model_dump() if isinstance(document, VectorDocument) else document
        )
        if document.source_id in sources:
            raise ValueError("duplicate source")
        sources.add(document.source_id)
        count += len(document.chunks)
        body_bytes += len(document.normalized_text.encode("utf-8"))
        if count > MAX_CHUNKS:
            raise ValueError("batch exceeds chunk limit")
        if body_bytes > MAX_BODY_BYTES:
            raise ValueError("batch exceeds body byte limit")
        validated.append(document)
    documents = validated
    payload = {"profile": profile.model_dump(), "documents": [d.model_dump() for d in documents]}
    return profile, documents, count, sha256(_canonical(payload)).hexdigest()


def _generation_id(value) -> UUID:
    try:
        return value if isinstance(value, UUID) else UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("invalid generation UUID") from None


def _physical_table(generation_id: UUID, stored: str | None = None) -> str:
    name = "g_" + generation_id.hex
    if stored is not None and stored != name:
        raise VectorError("invalid generation physical table")
    return name


def _check_expected(document: VectorDocument, current_sha256: str | None) -> None:
    """Compare a new write to the source version read under the scope lock."""
    if current_sha256 is None:
        if document.expected_current_sha256 is not None:
            raise VectorError("new source requires no expected current version")
    elif document.version_sha256 != current_sha256:
        if document.expected_current_sha256 != current_sha256:
            raise VectorError("source current version mismatch")


def _check_chunk_set(document: VectorDocument, stored: list[dict]) -> None:
    """Freeze the complete fact set, independently of profile-specific vectors.

    An empty set permits first creation. Ingest holds the source's scope lock
    until all chunks commit, so another writer cannot observe a partial set.
    """
    incoming = [
        {
            "key": c.key,
            "ordinal": c.ordinal,
            "start_offset": c.start,
            "end_offset": c.end,
            "text": c.text,
        }
        for c in document.chunks
    ]
    if stored and sorted(stored, key=lambda c: c["ordinal"]) != sorted(
        incoming, key=lambda c: c["ordinal"]
    ):
        raise VectorError("chunk definition set is immutable")


class VectorRepository:
    def __init__(self, dsn: str):
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("explicit database connection required")
        try:
            info = conninfo_to_dict(dsn)
        except psycopg.Error:
            raise VectorError("invalid database connection configuration") from None
        if any(not info.get(key, "").strip() for key in ("host", "dbname", "user")):
            raise ValueError("explicit database host, dbname and user required")
        if any(not host.strip() for host in info["host"].split(",")):
            raise ValueError("empty database host list item is not allowed")
        self._dsn = dsn

    @contextmanager
    def _transaction(self):
        try:
            with psycopg.connect(
                self._dsn,
                row_factory=dict_row,
                connect_timeout=3,
                options="-c statement_timeout=5000 -c lock_timeout=2000",
            ) as conn:
                yield conn
        except psycopg.Error:
            raise VectorError("vector database operation failed") from None

    def migrate(self) -> None:
        resources = sorted(
            (
                p
                for p in files("vka_core").joinpath("vector_sql").iterdir()
                if p.name.endswith(".sql")
            ),
            key=lambda p: p.name,
        )
        if not resources:
            raise VectorError("vector migrations missing")
        with self._transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(846271930129)")
            version = int(conn.execute("SHOW server_version_num").fetchone()["server_version_num"])
            if not 170000 <= version < 180000:
                raise VectorError("vector storage requires PostgreSQL 17")
            extension = conn.execute(
                "SELECT e.extversion, n.nspname FROM pg_extension e "
                "JOIN pg_namespace n ON n.oid=e.extnamespace WHERE e.extname='vector'"
            ).fetchone()
            if extension is None:
                available = conn.execute(
                    "SELECT 1 FROM pg_available_extension_versions "
                    "WHERE name='vector' AND version='0.8.6'"
                ).fetchone()
                if not available:
                    raise VectorError("vector 0.8.6 is not installed")
                conn.execute("CREATE EXTENSION vector WITH SCHEMA public VERSION '0.8.6'")
            elif extension != {"extversion": "0.8.6", "nspname": "public"}:
                raise VectorError("vector extension version or schema mismatch")
            exists = conn.execute("SELECT to_regnamespace('vka_vector') AS schema").fetchone()[
                "schema"
            ]
            if exists is None:
                conn.execute("CREATE SCHEMA vka_vector")
                conn.execute(
                    "CREATE TABLE vka_vector.migrations "
                    "(version text PRIMARY KEY, checksum text NOT NULL)"
                )
            applied = {
                r["version"]: r["checksum"]
                for r in conn.execute("SELECT version, checksum FROM vka_vector.migrations")
            }
            if exists is not None and not applied:
                raise VectorError("unrecognized vector schema")
            if applied.keys() - {p.name for p in resources}:
                raise VectorError("unknown vector migration version")
            for resource in resources:
                statement = resource.read_text(encoding="utf-8")
                checksum = sha256(statement.encode("utf-8")).hexdigest()
                if resource.name in applied:
                    if applied[resource.name] != checksum:
                        raise VectorError("vector migration checksum mismatch")
                    continue
                conn.execute(statement)
                conn.execute(
                    "INSERT INTO vka_vector.migrations VALUES (%s, %s)",
                    (resource.name, checksum),
                )
            self._backfill_current_relation_facts(conn)

    @staticmethod
    def migrate_sql006_on_connection(conn):
        """Apply only the pinned 0.37 to 0.38 SQL 006 upgrade on a held connection."""
        from vka_core.schema_upgrade import load_source_profile, verify_source_database

        profile = load_source_profile()
        if (
            getattr(conn, "autocommit", True)
            or conn.info.transaction_status != TransactionStatus.IDLE
            or "006_persistent_relations.sql" in profile["migrations"]["vka_vector"]
        ):
            raise VectorError("source database profile mismatch")
        try:
            verify_source_database(conn)
            conn.commit()
        except ValueError:
            conn.rollback()
            raise VectorError("source database profile mismatch") from None
        except Exception:
            conn.rollback()
            raise VectorError("source database profile mismatch") from None
        resource = files("vka_core").joinpath("vector_sql", "006_persistent_relations.sql")
        statement = resource.read_text(encoding="utf-8")
        checksum = sha256(statement.encode("utf-8")).hexdigest()
        if checksum != "b9ce610816afe3365a7d052859c1f65b1d12f8217b6796e163543a4df19e3eab":
            raise VectorError("vector migration checksum mismatch")
        try:
            with conn.transaction():
                conn.execute(statement)
                conn.execute(
                    "INSERT INTO vka_vector.migrations VALUES (%s, %s)",
                    ("006_persistent_relations.sql", checksum),
                )
                backfill = VectorRepository._backfill_current_relation_facts(conn)
        except VectorError:
            raise
        except Exception:
            raise VectorError("vector migration failed") from None
        return {
            "migration_sha256": checksum,
            "generation_count": backfill["generation_count"],
            "fact_count": backfill["fact_count"],
        }

    @staticmethod
    def _backfill_current_relation_facts(conn):
        """Explicit schema migration also materializes eligible existing snapshots."""
        generations = []
        with conn.cursor(name="relation_backfill_generations", row_factory=dict_row) as cursor:
            cursor.itersize = 100
            cursor.execute(
                "SELECT g.generation_id,g.owner_id,g.scope_id,g.physical_table "
                "FROM vka_vector.generations g JOIN vka_vector.scopes s "
                "ON s.owner_id=g.owner_id AND s.scope_id=g.scope_id "
                "WHERE NOT g.relations_ready AND g.state IN ('ready','active','retired') "
                "AND g.built_data_revision=s.data_revision "
                'ORDER BY g.owner_id COLLATE "C",g.scope_id COLLATE "C",g.generation_id '
                "LIMIT 10001"
            )
            for generation in cursor:
                if len(generations) == 10_000:
                    raise VectorError("relation_generation_limit")
                generations.append(generation)

        fact_count = 0
        for generation in generations:
            table = _physical_table(generation["generation_id"], generation["physical_table"])
            fact_count += VectorRepository._materialize_relation_facts(
                conn,
                generation["owner_id"],
                generation["scope_id"],
                generation["generation_id"],
                table,
            )
        return {"generation_count": len(generations), "fact_count": fact_count}

    @staticmethod
    def _lock_scope(conn, owner_id, scope_id, *, allow_purged=False):
        key = int.from_bytes(
            sha256(_canonical(["vka_vector", owner_id, scope_id])).digest()[:8],
            "big",
            signed=True,
        )
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
        if not allow_purged:
            row = conn.execute(
                "SELECT privacy_purged FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s",
                (owner_id, scope_id),
            ).fetchone()
            if row and row["privacy_purged"]:
                raise TopicPurged("topic_purged")

    @staticmethod
    def _receipt(row):
        return {
            "generation_id": str(row["generation_id"]),
            "profile_id": row["profile_id"],
            "chunk_count": row["chunk_count"],
        }

    def ingest(self, owner_id, scope_id, profile, documents, idempotency_key) -> dict:
        owner_id, scope_id, idempotency_key = map(
            _identifier, (owner_id, scope_id, idempotency_key)
        )
        profile, documents, count, payload_hash = _batch(profile, documents)
        from vka_core.lexical import LEXICAL_PROFILE, LexicalError, document_terms

        # Outside this repository's transaction. The bounded Worker publish
        # caller shares an outer transaction; its final lease fence still applies.
        try:
            lexical = {
                (document.source_id, chunk.key): document_terms(chunk.text)
                for document in documents
                for chunk in document.chunks
            }
        except LexicalError:
            raise VectorError("lexical preparation failed") from None
        with self._transaction() as conn:
            self._lock_scope(conn, owner_id, scope_id)
            current_sources = {}
            # Even an identical retry must not authorize a tombstoned source again.
            for document in documents:
                source = conn.execute(
                    "SELECT s.deleted, v.version_sha256 AS current_sha256 "
                    "FROM vka_vector.sources s LEFT JOIN vka_vector.versions v "
                    "ON v.version_id=s.current_version_id "
                    "WHERE s.owner_id=%s AND s.scope_id=%s AND s.source_id=%s",
                    (owner_id, scope_id, document.source_id),
                ).fetchone()
                if source and source["deleted"]:
                    raise VectorError("source is deleted")
                current_sources[document.source_id] = source
            previous = conn.execute(
                "SELECT * FROM vka_vector.generations "
                "WHERE owner_id=%s AND scope_id=%s AND idempotency_key=%s",
                (owner_id, scope_id, idempotency_key),
            ).fetchone()
            if previous:
                if previous["payload_sha256"] != payload_hash:
                    raise ValueError("idempotency payload differs")
                # An idempotent receipt is not authorization to read an active/retired table.
                if previous["profile_id"] != profile.profile_id:
                    raise VectorError("generation profile mismatch")
                _physical_table(previous["generation_id"], previous["physical_table"])
                return self._receipt(previous)
            # Check the whole batch before creating a generation or changing facts.
            # Identical retries above never apply a stale write or recheck old CAS.
            for document in documents:
                source = current_sources[document.source_id]
                _check_expected(document, source["current_sha256"] if source else None)
                version_id = _identity(
                    "version-v1", owner_id, scope_id, document.source_id, document.version_sha256
                )
                stored_chunks = conn.execute(
                    "SELECT key,ordinal,start_offset,end_offset,text FROM vka_vector.chunks "
                    "WHERE version_id=%s AND chunker_id=%s",
                    (version_id, document.chunker_id),
                ).fetchall()
                _check_chunk_set(document, stored_chunks)
            total = conn.execute(
                "SELECT count(*) AS n FROM vka_vector.generations "
                "WHERE owner_id=%s AND scope_id=%s",
                (owner_id, scope_id),
            ).fetchone()["n"]
            if total >= MAX_GENERATIONS:
                raise VectorError("scope generation limit reached")
            conn.execute(
                "INSERT INTO vka_vector.profiles "
                "(profile_id,model_revision,assets_sha256,dimension,preprocessing) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                tuple(profile.model_dump().values()),
            )
            stored_profile = conn.execute(
                "SELECT * FROM vka_vector.profiles WHERE profile_id=%s",
                (profile.profile_id,),
            ).fetchone()
            if stored_profile != profile.model_dump():
                raise VectorError("profile definition is immutable")
            generation_id = uuid4()
            table = _physical_table(generation_id)
            conn.execute(
                "INSERT INTO vka_vector.generations "
                "(generation_id,owner_id,scope_id,profile_id,physical_table,state,"
                "idempotency_key,payload_sha256,chunk_count,lexical_profile_id) "
                "VALUES (%s,%s,%s,%s,%s,'ready',%s,%s,%s,%s)",
                (
                    generation_id,
                    owner_id,
                    scope_id,
                    profile.profile_id,
                    table,
                    idempotency_key,
                    payload_hash,
                    count,
                    LEXICAL_PROFILE,
                ),
            )
            conn.execute(
                sql.SQL(
                    "CREATE TABLE vka_vector.{} ("
                    "chunk_id text PRIMARY KEY REFERENCES vka_vector.chunks(chunk_id), "
                    "embedding public.vector(1024) NOT NULL, lexical tsvector NOT NULL)"
                ).format(sql.Identifier(table))
            )
            for document in documents:
                self._write_document(conn, owner_id, scope_id, document, table, lexical)
            conn.execute(
                sql.SQL("CREATE INDEX ON vka_vector.{} USING GIN (lexical)").format(
                    sql.Identifier(table)
                )
            )
            self._materialize_relation_facts(conn, owner_id, scope_id, generation_id, table)
            conn.execute(
                "UPDATE vka_vector.generations SET built_data_revision="
                "(SELECT data_revision FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s),"
                "size_bytes=pg_total_relation_size(%s::regclass) WHERE generation_id=%s",
                (owner_id, scope_id, "vka_vector." + table, generation_id),
            )
            return {
                "generation_id": str(generation_id),
                "profile_id": profile.profile_id,
                "chunk_count": count,
            }

    @staticmethod
    def _materialize_relation_facts(conn, owner_id, scope_id, generation_id, table):
        statement = sql.SQL(
            "SELECT e.chunk_id,s.source_id,v.version_sha256,c.start_offset AS start,c.text "
            "FROM vka_vector.{} e "
            "JOIN vka_vector.chunks c ON c.chunk_id=e.chunk_id "
            "JOIN vka_vector.versions v ON v.version_id=c.version_id "
            "JOIN vka_vector.sources s ON s.owner_id=v.owner_id AND s.scope_id=v.scope_id "
            "AND s.source_id=v.source_id "
            "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
            "AND s.current_version_id=v.version_id "
            'ORDER BY s.source_id COLLATE "C",c.start_offset,e.chunk_id'
        ).format(sql.Identifier(table))
        insert_statement = (
            "INSERT INTO vka_vector.relation_facts "
            "(owner_id,scope_id,generation_id,source_id,version_sha256,chunk_id,"
            "start_offset,end_offset,subject,predicate,object,quote) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        )
        batch = []
        fact_count = 0
        with conn.cursor(name="relation_backfill_chunks", row_factory=dict_row) as cursor:
            cursor.itersize = 500
            cursor.execute(statement, (owner_id, scope_id))
            for fact in iter_ordered_declarations(cursor):
                batch.append(
                    (
                        owner_id,
                        scope_id,
                        generation_id,
                        fact["source_id"],
                        fact["version_sha256"],
                        fact["chunk_id"],
                        fact["start"],
                        fact["end"],
                        fact["subject"],
                        fact["predicate"],
                        fact["object"],
                        fact["quote"],
                    )
                )
                fact_count += 1
                if len(batch) == 500:
                    with conn.cursor() as insert_cursor:
                        insert_cursor.executemany(insert_statement, batch)
                    batch.clear()
        if batch:
            with conn.cursor() as insert_cursor:
                insert_cursor.executemany(insert_statement, batch)
        conn.execute(
            "UPDATE vka_vector.generations SET relations_ready=true WHERE generation_id=%s",
            (generation_id,),
        )
        return fact_count

    @staticmethod
    def _write_document(conn, owner_id, scope_id, document, table, lexical=None):
        source = (owner_id, scope_id, document.source_id)
        version_id = _identity("version-v1", *source, document.version_sha256)
        conn.execute(
            "INSERT INTO vka_vector.sources(owner_id,scope_id,source_id) "
            "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            source,
        )
        conn.execute(
            "INSERT INTO vka_vector.versions "
            "(version_id,owner_id,scope_id,source_id,version_sha256,normalized_text) "
            "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (version_id, *source, document.version_sha256, document.normalized_text),
        )
        for chunk in document.chunks:
            chunk_id = _identity(
                "chunk-v1",
                version_id,
                document.chunker_id,
                chunk.ordinal,
                chunk.start,
                chunk.end,
                chunk.key,
            )
            conn.execute(
                "INSERT INTO vka_vector.chunks "
                "(chunk_id,version_id,chunker_id,key,ordinal,start_offset,end_offset,text) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (
                    chunk_id,
                    version_id,
                    document.chunker_id,
                    chunk.key,
                    chunk.ordinal,
                    chunk.start,
                    chunk.end,
                    chunk.text,
                ),
            )
            if lexical is None:
                conn.execute(
                    sql.SQL(
                        "INSERT INTO vka_vector.{} (chunk_id,embedding) "
                        "VALUES (%s,%s::public.vector)"
                    ).format(sql.Identifier(table)),
                    (chunk_id, _literal(chunk.vector)),
                )
            else:
                conn.execute(
                    sql.SQL(
                        "INSERT INTO vka_vector.{} (chunk_id,embedding,lexical) "
                        "VALUES (%s,%s::public.vector,to_tsvector('pg_catalog.simple',%s))"
                    ).format(sql.Identifier(table)),
                    (chunk_id, _literal(chunk.vector), lexical[(document.source_id, chunk.key)]),
                )
        conn.execute(
            "UPDATE vka_vector.sources SET current_version_id=%s "
            "WHERE owner_id=%s AND scope_id=%s AND source_id=%s",
            (version_id, *source),
        )

    @staticmethod
    def _generation(conn, owner_id, scope_id, generation_id, profile_id):
        row = conn.execute(
            "SELECT * FROM vka_vector.generations WHERE generation_id=%s "
            "AND owner_id=%s AND scope_id=%s AND profile_id=%s AND state='ready'",
            (generation_id, owner_id, scope_id, profile_id),
        ).fetchone()
        if row is None:
            raise VectorError("ready generation context mismatch")
        return _physical_table(generation_id, row["physical_table"])

    @staticmethod
    def _visible_query(table, scored=False, *, provenance=False, source_metadata=False):
        score = (
            sql.SQL(", 1 - (e.embedding OPERATOR(public.<=>) %s::public.vector) AS score")
            if scored
            else sql.SQL("")
        )
        metadata_select = (
            sql.SQL(
                ", CASE WHEN src.media_type='application/pdf' THEN "
                "jsonb_build_object('page_count',src.page_count,'ranges',"
                "CASE WHEN jsonb_typeof(src.page_ranges)='array' THEN src.page_ranges "
                "ELSE 'null'::jsonb END) "
                "END AS pdf_page_map"
            )
            if provenance and source_metadata
            else sql.SQL(", NULL::jsonb AS pdf_page_map")
            if provenance
            else sql.SQL("")
        )
        metadata_join = (
            sql.SQL(
                " LEFT JOIN LATERAL ("
                "SELECT i.media_type,i.page_count,"
                "spec.value->'_source_result'->'page_ranges' AS page_ranges "
                "FROM vka_source.items i "
                "JOIN vka_source.runs r ON r.task_id=i.task_id "
                "JOIN vka_queue.tasks t ON t.id=r.result_import_id AND t.state='succeeded' "
                "CROSS JOIN LATERAL jsonb_array_elements(r.specifications) AS spec(value) "
                "WHERE i.owner_id=v.owner_id AND i.scope_id=v.scope_id "
                "AND i.source_id=v.source_id AND i.version_sha256=v.version_sha256 "
                "AND spec.value->>'source_id'=i.source_id "
                "ORDER BY t.updated_at DESC,t.id DESC LIMIT 1"
                ") src ON true"
            )
            if source_metadata
            else sql.SQL("")
        )
        return sql.SQL(
            "SELECT c.chunk_id, v.source_id, v.version_sha256, c.key, c.text, "
            'c.start_offset AS start, c.end_offset AS "end", '
            "%s::text AS generation_id, %s::text AS profile_id{}{}{} "
            "FROM vka_vector.{} e JOIN vka_vector.chunks c ON c.chunk_id=e.chunk_id "
            "JOIN vka_vector.versions v ON v.version_id=c.version_id "
            "JOIN vka_vector.sources s ON s.owner_id=v.owner_id AND s.scope_id=v.scope_id "
            "AND s.source_id=v.source_id "
            "{} "
            "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
            "AND s.current_version_id=v.version_id "
        ).format(
            score,
            sql.SQL(", c.chunker_id AS chunker, c.ordinal") if provenance else sql.SQL(""),
            metadata_select,
            sql.Identifier(table),
            metadata_join,
        )

    def search(
        self, owner_id, scope_id, generation_id, profile_id, query_vector, k=5
    ) -> list[dict]:
        owner_id, scope_id, profile_id = map(_identifier, (owner_id, scope_id, profile_id))
        generation_id = _generation_id(generation_id)
        vector = _vector(query_vector)
        if type(k) is not int or not 1 <= k <= 50:
            raise ValueError("k must be between 1 and 50")
        with self._transaction() as conn:
            self._lock_scope(conn, owner_id, scope_id)
            table = self._generation(conn, owner_id, scope_id, generation_id, profile_id)
            statement = self._visible_query(table, scored=True) + sql.SQL(
                'ORDER BY score DESC, c.chunk_id COLLATE "C" ASC LIMIT %s'
            )
            return conn.execute(
                statement, (str(generation_id), profile_id, _literal(vector), owner_id, scope_id, k)
            ).fetchall()

    def resolve_hits(self, owner_id, scope_id, generation_id, profile_id, chunk_ids) -> list[dict]:
        owner_id, scope_id, profile_id = map(_identifier, (owner_id, scope_id, profile_id))
        generation_id = _generation_id(generation_id)
        if not isinstance(chunk_ids, list) or len(chunk_ids) > MAX_CHUNKS:
            raise ValueError("invalid chunk ID batch size")
        for chunk_id in chunk_ids:
            _digest(chunk_id)
        with self._transaction() as conn:
            self._lock_scope(conn, owner_id, scope_id)
            table = self._generation(conn, owner_id, scope_id, generation_id, profile_id)
            rows = conn.execute(
                self._visible_query(table) + sql.SQL("AND c.chunk_id = ANY(%s::text[])"),
                (str(generation_id), profile_id, owner_id, scope_id, chunk_ids),
            ).fetchall()
            visible = {r["chunk_id"]: r for r in rows}
            return [dict(visible[key]) for key in chunk_ids if key in visible]

    def delete_source(self, owner_id, scope_id, source_id) -> bool:
        """Persist a tombstone; return whether the source was ever ingested.

        Repeated deletion returns the same bool. A never-ingested source returns
        False but still blocks a first ingest arriving after the deletion.
        """
        owner_id, scope_id, source_id = map(_identifier, (owner_id, scope_id, source_id))
        with self._transaction() as conn:
            self._lock_scope(conn, owner_id, scope_id)
            row = conn.execute(
                "SELECT current_version_id FROM vka_vector.sources "
                "WHERE owner_id=%s AND scope_id=%s AND source_id=%s",
                (owner_id, scope_id, source_id),
            ).fetchone()
            # Tombstone even a source whose first ingest has not arrived yet.
            conn.execute(
                "INSERT INTO vka_vector.sources(owner_id,scope_id,source_id,deleted) "
                "VALUES (%s,%s,%s,true) ON CONFLICT (owner_id,scope_id,source_id) "
                "DO UPDATE SET deleted=true",
                (owner_id, scope_id, source_id),
            )
            return row is not None and row["current_version_id"] is not None
