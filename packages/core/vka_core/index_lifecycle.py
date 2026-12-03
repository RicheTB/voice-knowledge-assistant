"""Atomic index activation and bounded readers; no physical garbage collection."""

from datetime import timezone
from uuid import uuid4

from psycopg import sql

from vka_core.evidence_relations import MAX_EDGES
from vka_core.vector_store import (
    MAX_CHUNKS,
    VectorError,
    VectorRepository,
    _digest,
    _generation_id,
    _identifier,
    _physical_table,
    _vector,
)

MAX_READERS = 128
HARD_LEASE_SECONDS = 300
TOPIC_RELATION_CHUNKS = 64


class IndexSnapshotChanged(VectorError):
    """The reader snapshot is no longer the currently deliverable snapshot."""


class RelationScopeLimit(VectorError):
    """The current visible topic exceeds the complete relation scan budget."""


class RelationIndexNotReady(VectorError):
    """The active generation predates persistent relation materialization."""


class LexicalIndexNotReady(VectorError):
    """Explicit rebuild is needed before this generation supports hybrid search."""


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("integer outside allowed range")
    return value


class IndexRepository(VectorRepository):
    @staticmethod
    def _scope(conn, owner, scope):
        row = conn.execute(
            "SELECT * FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s",
            (owner, scope),
        ).fetchone()
        if row is None:
            raise VectorError("index scope does not exist")
        return row

    @staticmethod
    def _registered(conn, owner, scope, generation, profile=None):
        row = conn.execute(
            "SELECT * FROM vka_vector.generations "
            "WHERE owner_id=%s AND scope_id=%s AND generation_id=%s",
            (owner, scope, generation),
        ).fetchone()
        if row is None or (profile is not None and row["profile_id"] != profile):
            raise VectorError("index generation context mismatch")
        _physical_table(generation, row["physical_table"])
        return row

    @staticmethod
    def _activation_receipt(scope, generation):
        return {
            "generation_id": str(generation["generation_id"]),
            "profile_id": generation["profile_id"],
            "index_revision": scope["index_revision"],
            "data_revision": scope["data_revision"],
        }

    def status(self, owner_id, scope_id, *, include_lexical=False):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            row = conn.execute(
                "SELECT * FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s",
                (owner, scope),
            ).fetchone()
            profile = None
            active = row["active_generation_id"] if row else None
            if active is not None:
                generation = self._registered(conn, owner, scope, active)
                if generation["state"] != "active":
                    raise VectorError("active index registry mismatch")
                profile = generation["profile_id"]
            count = conn.execute(
                "SELECT count(*) AS n FROM vka_vector.generations "
                "WHERE owner_id=%s AND scope_id=%s",
                (owner, scope),
            ).fetchone()["n"]
            live = conn.execute(
                "SELECT count(*) AS n FROM vka_vector.reader_leases WHERE owner_id=%s "
                "AND scope_id=%s AND expires_at>clock_timestamp()",
                (owner, scope),
            ).fetchone()["n"]
            result = {
                "active_generation_id": str(active) if active else None,
                "profile_id": profile,
                "index_revision": row["index_revision"] if row else 0,
                "data_revision": row["data_revision"] if row else 0,
                "live_leases": live,
                "generation_count": count,
            }
            if include_lexical:
                result["lexical_profile_id"] = (
                    generation.get("lexical_profile_id") if active else None
                )
            return result

    @staticmethod
    def _validate_candidate(conn, owner, scope, generation):
        table = _physical_table(generation["generation_id"], generation["physical_table"])
        # Every row must be a current, non-deleted fact in the exact owner/scope.
        valid = conn.execute(
            sql.SQL(
                "SELECT count(*) AS n FROM vka_vector.{} e "
                "JOIN vka_vector.chunks c ON c.chunk_id=e.chunk_id "
                "JOIN vka_vector.versions v ON v.version_id=c.version_id "
                "JOIN vka_vector.sources s ON s.owner_id=v.owner_id AND s.scope_id=v.scope_id "
                "AND s.source_id=v.source_id WHERE s.owner_id=%s AND s.scope_id=%s "
                "AND NOT s.deleted AND s.current_version_id=v.version_id"
            ).format(sql.Identifier(table)),
            (owner, scope),
        ).fetchone()["n"]
        total = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM vka_vector.{}").format(sql.Identifier(table))
        ).fetchone()["n"]
        if total != generation["chunk_count"] or valid != total:
            raise VectorError("candidate contains stale or missing chunks")
        missing = conn.execute(
            sql.SQL(
                "SELECT 1 FROM vka_vector.sources s WHERE s.owner_id=%s AND s.scope_id=%s "
                "AND NOT s.deleted AND s.current_version_id IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM vka_vector.{} e JOIN vka_vector.chunks c "
                "ON c.chunk_id=e.chunk_id WHERE c.version_id=s.current_version_id) LIMIT 1"
            ).format(sql.Identifier(table)),
            (owner, scope),
        ).fetchone()
        if missing:
            raise VectorError("candidate does not cover the current scope")

    def activate(self, owner_id, scope_id, generation_id, profile_id, expected_index_revision):
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        target = _generation_id(generation_id)
        expected = _integer(expected_index_revision, 0, 2**63 - 2)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            state = self._scope(conn, owner, scope)
            generation = self._registered(conn, owner, scope, target, profile)
            if state["active_generation_id"] == target and state["index_revision"] == expected + 1:
                if generation["state"] != "active":
                    raise VectorError("active index registry mismatch")
                return self._activation_receipt(state, generation)
            if state["index_revision"] != expected:
                raise VectorError("index revision conflict")
            if generation["state"] not in ("ready", "retired"):
                raise VectorError("generation is not an activation candidate")
            if generation["built_data_revision"] != state["data_revision"]:
                raise VectorError("candidate data revision is stale; rebuild required")
            if not generation.get("relations_ready", False):
                raise RelationIndexNotReady("relation_index_not_ready")
            self._validate_candidate(conn, owner, scope, generation)
            previous = state["active_generation_id"]
            if previous is not None:
                old = self._registered(conn, owner, scope, previous)
                if old["state"] != "active":
                    raise VectorError("active index registry mismatch")
                conn.execute(
                    "UPDATE vka_vector.generations SET state='retired',"
                    "retired_at=clock_timestamp() "
                    "WHERE generation_id=%s",
                    (previous,),
                )
            conn.execute(
                "UPDATE vka_vector.generations SET state='active',activated_at=clock_timestamp(),"
                "retired_at=NULL WHERE generation_id=%s",
                (target,),
            )
            state = conn.execute(
                "UPDATE vka_vector.scopes SET active_generation_id=%s,"
                "index_revision=index_revision+1 WHERE owner_id=%s AND scope_id=%s RETURNING *",
                (target, owner, scope),
            ).fetchone()
            return self._activation_receipt(state, generation)

    @staticmethod
    def _lease_receipt(lease):
        return {
            "lease_token": str(lease["lease_token"]),
            "generation_id": str(lease["generation_id"]),
            "profile_id": lease["profile_id"],
            "index_revision": lease["index_revision"],
            "data_revision": lease["data_revision"],
            "expires_at": lease["expires_at"].astimezone(timezone.utc).isoformat(),
            "hard_expires_at": lease["hard_expires_at"].astimezone(timezone.utc).isoformat(),
        }

    def acquire(self, owner_id, scope_id, profile_id, ttl_seconds=30):
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        ttl = _integer(ttl_seconds, 1, 60)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            state = self._scope(conn, owner, scope)
            if state["active_generation_id"] is None:
                raise VectorError("scope has no active index")
            generation = self._registered(
                conn, owner, scope, state["active_generation_id"], profile
            )
            if generation["state"] != "active":
                raise VectorError("active index registry mismatch")
            conn.execute(
                "DELETE FROM vka_vector.reader_leases WHERE owner_id=%s AND scope_id=%s "
                "AND expires_at<=clock_timestamp()",
                (owner, scope),
            )
            count = conn.execute(
                "SELECT count(*) AS n FROM vka_vector.reader_leases "
                "WHERE owner_id=%s AND scope_id=%s",
                (owner, scope),
            ).fetchone()["n"]
            if count >= MAX_READERS:
                raise VectorError("scope reader lease limit reached")
            row = conn.execute(
                "INSERT INTO vka_vector.reader_leases "
                "(lease_token,owner_id,scope_id,generation_id,profile_id,index_revision,data_revision,"
                "expires_at,hard_expires_at) SELECT %s,%s,%s,%s,%s,%s,%s,"
                "now+(%s * interval '1 second'),now+(%s * interval '1 second') "
                "FROM (SELECT clock_timestamp() AS now) t RETURNING *",
                (
                    uuid4(),
                    owner,
                    scope,
                    generation["generation_id"],
                    profile,
                    state["index_revision"],
                    state["data_revision"],
                    ttl,
                    HARD_LEASE_SECONDS,
                ),
            ).fetchone()
            return self._lease_receipt(row)

    def _lease(self, conn, owner, scope, token, profile=None):
        lease = conn.execute(
            "SELECT * FROM vka_vector.reader_leases WHERE owner_id=%s AND scope_id=%s "
            "AND lease_token=%s AND expires_at>clock_timestamp() "
            "AND hard_expires_at>clock_timestamp()",
            (owner, scope, token),
        ).fetchone()
        if lease is None or (profile is not None and lease["profile_id"] != profile):
            raise VectorError("reader lease missing, expired or context mismatch")
        generation = self._registered(
            conn, owner, scope, lease["generation_id"], lease["profile_id"]
        )
        if generation["state"] not in ("active", "retired"):
            raise VectorError("leased generation is not readable")
        return lease, generation["physical_table"]

    def renew(self, owner_id, scope_id, lease_token, ttl_seconds=30):
        owner, scope = map(_identifier, (owner_id, scope_id))
        token = _generation_id(lease_token)
        ttl = _integer(ttl_seconds, 1, 60)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            self._lease(conn, owner, scope, token)
            row = conn.execute(
                "UPDATE vka_vector.reader_leases SET expires_at=LEAST(hard_expires_at,"
                "clock_timestamp()+(%s * interval '1 second')) WHERE lease_token=%s "
                "AND expires_at>clock_timestamp() AND hard_expires_at>clock_timestamp() "
                "RETURNING *",
                (ttl, token),
            ).fetchone()
            if row is None:
                raise VectorError("reader lease expired during renewal")
            return self._lease_receipt(row)

    def release(self, owner_id, scope_id, lease_token):
        owner, scope = map(_identifier, (owner_id, scope_id))
        token = _generation_id(lease_token)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            return (
                conn.execute(
                    "DELETE FROM vka_vector.reader_leases WHERE owner_id=%s AND scope_id=%s "
                    "AND lease_token=%s RETURNING lease_token",
                    (owner, scope, token),
                ).fetchone()
                is not None
            )

    def search_leased(self, owner_id, scope_id, lease_token, profile_id, query_vector, k=5):
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token, vector = _generation_id(lease_token), _vector(query_vector)
        k = _integer(k, 1, 50)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            lease, table = self._lease(conn, owner, scope, token, profile)
            rows = conn.execute(
                self._visible_query(table, scored=True)
                + sql.SQL('ORDER BY score DESC,c.chunk_id COLLATE "C" ASC LIMIT %s'),
                (
                    str(lease["generation_id"]),
                    profile,
                    "[" + ",".join(map(repr, vector)) + "]",
                    owner,
                    scope,
                    k,
                ),
            ).fetchall()
            self._lease(conn, owner, scope, token, profile)
            return rows

    def resolve_leased(self, owner_id, scope_id, lease_token, profile_id, chunk_ids):
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token = _generation_id(lease_token)
        if not isinstance(chunk_ids, list) or len(chunk_ids) > MAX_CHUNKS:
            raise ValueError("invalid chunk ID batch size")
        for chunk in chunk_ids:
            _digest(chunk)
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            lease, table = self._lease(conn, owner, scope, token, profile)
            rows = conn.execute(
                self._visible_query(table) + sql.SQL("AND c.chunk_id=ANY(%s::text[])"),
                (str(lease["generation_id"]), profile, owner, scope, chunk_ids),
            ).fetchall()
            self._lease(conn, owner, scope, token, profile)
            visible = {r["chunk_id"]: r for r in rows}
            return [dict(visible[key]) for key in chunk_ids if key in visible]

    def _lock_current_snapshot(self, conn, owner, scope, token, profile):
        """Lock and validate current delivery context; callers must recheck the lease."""
        self._lock_scope(conn, owner, scope)
        lease, table = self._lease(conn, owner, scope, token, profile)
        state = self._scope(conn, owner, scope)
        if (
            state["active_generation_id"] != lease["generation_id"]
            or state["index_revision"] != lease["index_revision"]
            or state["data_revision"] != lease["data_revision"]
        ):
            raise IndexSnapshotChanged("index snapshot changed")
        return lease, table

    def read_topic_relation_rows(self, owner_id, scope_id, lease_token, profile_id) -> list[dict]:
        """Read the complete visible topic or reject it if it exceeds the relation budget."""
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token = _generation_id(lease_token)
        with self._transaction() as conn:
            lease, table = self._lock_current_snapshot(conn, owner, scope, token, profile)
            rows = conn.execute(
                self._visible_query(table, provenance=True)
                + sql.SQL('ORDER BY c.chunk_id COLLATE "C" ASC LIMIT %s'),
                (str(lease["generation_id"]), profile, owner, scope, TOPIC_RELATION_CHUNKS + 1),
            ).fetchall()
            self._lease(conn, owner, scope, token, profile)
            if len(rows) > TOPIC_RELATION_CHUNKS:
                raise RelationScopeLimit("relation_scope_limit")
            return [dict(row) for row in rows]

    def read_entity_relation_rows(
        self, owner_id, scope_id, lease_token, profile_id, entity, direction
    ) -> list[dict]:
        """Fetch indexed direct and adjacent facts from the exact current generation."""
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token = _generation_id(lease_token)
        if direction not in {"outgoing", "incoming"}:
            raise ValueError("invalid relation direction")
        if not isinstance(entity, str) or not 1 <= len(entity) <= 64:
            raise ValueError("invalid relation entity")
        near_column, far_column = (
            ("subject", "object") if direction == "outgoing" else ("object", "subject")
        )
        with self._transaction() as conn:
            lease, _ = self._lock_current_snapshot(conn, owner, scope, token, profile)
            generation = self._registered(conn, owner, scope, lease["generation_id"], profile)
            if not generation.get("relations_ready", False):
                raise RelationIndexNotReady("relation_index_not_ready")

            def fetch(column, values, limit, exclude_column=None):
                exclusion = (
                    sql.SQL("AND f.{}<>%s ").format(sql.Identifier(exclude_column))
                    if exclude_column
                    else sql.SQL("")
                )
                params = [owner, scope, lease["generation_id"], values]
                if exclude_column:
                    params.append(entity)
                params.append(limit)
                statement = sql.SQL(
                    "SELECT f.subject,f.predicate,f.object,f.chunk_id,f.source_id,"
                    "f.version_sha256,f.start_offset AS start,f.end_offset AS end,f.quote,"
                    "c.chunker_id AS evidence_chunker,c.ordinal AS evidence_ordinal,"
                    "c.start_offset AS evidence_start,c.end_offset AS evidence_end,"
                    "c.text AS evidence_text FROM vka_vector.relation_facts f "
                    "JOIN vka_vector.chunks c ON c.chunk_id=f.chunk_id "
                    "JOIN vka_vector.versions v ON v.owner_id=f.owner_id "
                    "AND v.scope_id=f.scope_id AND v.source_id=f.source_id "
                    "AND v.version_sha256=f.version_sha256 "
                    "JOIN vka_vector.sources s ON s.owner_id=f.owner_id "
                    "AND s.scope_id=f.scope_id AND s.source_id=f.source_id "
                    "WHERE f.owner_id=%s AND f.scope_id=%s AND f.generation_id=%s "
                    "AND NOT s.deleted AND s.current_version_id=v.version_id "
                    "AND f.{}=ANY(%s::text[]) {} "
                    'ORDER BY f.source_id COLLATE "C",f.start_offset,f.chunk_id COLLATE "C" '
                    "LIMIT %s"
                ).format(sql.Identifier(column), exclusion)
                return conn.execute(statement, params).fetchall()

            direct = fetch(near_column, [entity], MAX_EDGES + 1)
            if len(direct) > MAX_EDGES:
                self._lease(conn, owner, scope, token, profile)
                return [dict(row) for row in direct]
            if direct:
                neighbors = list(
                    dict.fromkeys(row["object"] if direction == "outgoing" else row["subject"]
                                  for row in direct)
                )
                remaining = MAX_EDGES - len(direct)
                extensions = fetch(near_column, neighbors, remaining + 1, far_column)
            else:
                extensions = []
            self._lease(conn, owner, scope, token, profile)
            return [dict(row) for row in (*direct, *extensions)]

    def resolve_current_snapshot(self, owner_id, scope_id, lease_token, profile_id, chunk_ids):
        """Revalidate the delivery snapshot and visible evidence under one scope lock.

        Retired readers remain supported by resolve_leased; this stricter API
        refuses even same-data index switches and ABA changes before delivery.
        No lock can retract bytes after this transaction commits.
        """
        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token = _generation_id(lease_token)
        if not isinstance(chunk_ids, list) or len(chunk_ids) > MAX_CHUNKS:
            raise ValueError("invalid chunk ID batch size")
        for chunk in chunk_ids:
            _digest(chunk)
        if len(set(chunk_ids)) != len(chunk_ids):
            raise ValueError("duplicate chunk IDs")
        with self._transaction() as conn:
            lease, table = self._lock_current_snapshot(conn, owner, scope, token, profile)
            has_source_metadata = conn.execute(
                "SELECT to_regclass('vka_source.items') IS NOT NULL AS available", ()
            ).fetchone()["available"]
            rows = conn.execute(
                self._visible_query(
                    table, provenance=True, source_metadata=has_source_metadata
                )
                + sql.SQL("AND c.chunk_id=ANY(%s::text[])"),
                (str(lease["generation_id"]), profile, owner, scope, chunk_ids),
            ).fetchall()
            self._lease(conn, owner, scope, token, profile)
            visible = {r["chunk_id"]: r for r in rows}
            return [dict(visible[key]) for key in chunk_ids if key in visible]

    def lexical_leased(self, owner_id, scope_id, lease_token, profile_id, expression, k=50):
        """FTS candidates from the exact leased physical generation, with current facts only."""
        import re

        from vka_core.lexical import LEXICAL_PROFILE

        owner, scope, profile = map(_identifier, (owner_id, scope_id, profile_id))
        token = _generation_id(lease_token)
        k = _integer(k, 1, 50)
        if not isinstance(expression, str) or len(expression) > 256 * 1024:
            raise ValueError("invalid lexical query")
        parts = expression.split(" | ") if expression else []
        if (
            len(parts) > 768
            or len(set(parts)) != len(parts)
            or any(
                re.fullmatch(r"(?:x(?:[0-9a-f]{2}){1,120}|h[0-9a-f]{64})", part) is None
                for part in parts
            )
        ):
            raise ValueError("invalid lexical query")
        with self._transaction() as conn:
            self._lock_scope(conn, owner, scope)
            lease, table = self._lease(conn, owner, scope, token, profile)
            generation = self._registered(conn, owner, scope, lease["generation_id"], profile)
            if generation.get("lexical_profile_id") != LEXICAL_PROFILE:
                raise LexicalIndexNotReady("lexical_index_not_ready")
            rows = []
            if parts:
                rows = conn.execute(
                    sql.SQL(
                        "SELECT c.chunk_id, ts_rank(e.lexical,q.value,32) AS score "
                        "FROM vka_vector.{} e CROSS JOIN "
                        "(SELECT to_tsquery('pg_catalog.simple',%s) AS value) q "
                        "JOIN vka_vector.chunks c ON c.chunk_id=e.chunk_id "
                        "JOIN vka_vector.versions v ON v.version_id=c.version_id "
                        "JOIN vka_vector.sources s ON s.owner_id=v.owner_id "
                        "AND s.scope_id=v.scope_id AND s.source_id=v.source_id "
                        "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
                        "AND s.current_version_id=v.version_id AND e.lexical @@ q.value "
                        'ORDER BY score DESC,c.chunk_id COLLATE "C" ASC LIMIT %s'
                    ).format(sql.Identifier(table)),
                    (expression, owner, scope, k),
                ).fetchall()
            self._lease(conn, owner, scope, token, profile)
            return rows
