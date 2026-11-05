"""Bounded local TXT snapshots and fenced, atomic index publication."""

import hashlib
import json
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb

from vka_core.embedding_eval import ASSETS_SHA256, PROFILE, REVISION
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError, QueueRepository
from vka_core.text_import import _read_regular
from vka_core.vector_store import VectorProfile, _digest, _generation_id, _identifier, _vector

MAX_IMPORT_BYTES = 65536
MAX_IMPORT_CHUNKS = 64
CHUNKER = "unicode-window-v1-256-32"
ERROR_CODES = {
    "encoding_failed",
    "resource_limit",
    "monitor_failed",
    "snapshot_stale",
    "input_invalid",
    "index_failed",
}


class ImportJobError(QueueError):
    def __init__(self, code="operation_failed"):
        self.code = code
        super().__init__(code)


def _hash(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def import_profile():
    return VectorProfile(
        profile_id=PROFILE,
        model_revision=REVISION,
        assets_sha256=ASSETS_SHA256,
        preprocessing="NFC_LF_v1_CLS_L2_512_no_truncation",
    )


def _chunks(source, text, digest):
    count = 1 + max(0, (len(text) - 256 + 223) // 224)
    if count > MAX_IMPORT_CHUNKS:
        raise ValueError("too many import chunks")
    return [
        dict(
            key=_hash(["import-chunk-v1", source, digest, CHUNKER, i]),
            ordinal=i,
            start=i * 224,
            end=min(i * 224 + 256, len(text)),
            text=text[i * 224 : i * 224 + 256],
        )
        for i in range(count)
    ]


def validate_documents(documents):
    if not isinstance(documents, list) or not 1 <= len(documents) <= 16:
        raise ValueError("invalid import batch")
    result, sources, raw_bytes, normalized_bytes, count = [], set(), 0, 0, 0
    for doc in documents:
        if not isinstance(doc, dict) or set(doc) != {
            "source_id",
            "raw_sha256",
            "raw_size",
            "version_sha256",
            "normalized_text",
            "chunks",
        }:
            raise ValueError("invalid import document")
        source = _identifier(doc["source_id"])
        if source in sources:
            raise ValueError("duplicate source")
        sources.add(source)
        text = doc["normalized_text"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_IMPORT_BYTES
            or "\0" in text
            or "\r" in text
            or text.startswith("\ufeff")
            or unicodedata.normalize("NFC", text) != text
        ):
            raise ValueError("invalid normalized text")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if doc["version_sha256"] != digest:
            raise ValueError("import text hash mismatch")
        _digest(doc["raw_sha256"])
        if type(doc["raw_size"]) is not int or not 1 <= doc["raw_size"] <= MAX_IMPORT_BYTES:
            raise ValueError("invalid raw size")
        chunks = _chunks(source, text, digest)
        if any(not chunk["text"].strip() for chunk in chunks):
            raise ValueError("blank import chunks are not supported")
        if doc["chunks"] != chunks:
            raise ValueError("incomplete or altered import chunks")
        raw_bytes += doc["raw_size"]
        normalized_bytes += len(text.encode("utf-8"))
        count += len(chunks)
        if max(raw_bytes, normalized_bytes) > MAX_IMPORT_BYTES or count > MAX_IMPORT_CHUNKS:
            raise ValueError("import batch exceeds limit")
        result.append(dict(doc, chunks=chunks))
    return sorted(result, key=lambda d: d["source_id"])


def load_documents(entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
        raise ValueError("invalid import manifest")
    uploaded = []
    total = 0
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"source_id", "path"}:
            raise ValueError("invalid import manifest entry")
        source, path = _identifier(entry["source_id"]), Path(entry["path"])
        if not path.is_absolute() or path.suffix.lower() != ".txt":
            raise ValueError("explicit absolute TXT path required")
        raw = _read_regular(path)
        total += len(raw)
        if total > MAX_IMPORT_BYTES:
            raise ValueError("import bytes exceed limit")
        uploaded.append(dict(source_id=source, raw=raw))
    return documents_from_bytes(uploaded)


def documents_from_bytes(entries):
    """Normalize bounded in-memory uploads with exactly the file-import semantics."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
        raise ValueError("invalid import batch")
    documents, total = [], 0
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"source_id", "raw"}:
            raise ValueError("invalid upload entry")
        source, raw = _identifier(entry["source_id"]), entry["raw"]
        if not isinstance(raw, bytes):
            raise ValueError("upload bytes required")
        total += len(raw)
        if total > MAX_IMPORT_BYTES:
            raise ValueError("import bytes exceed limit")
        text = unicodedata.normalize(
            "NFC", raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        )
        digest = hashlib.sha256(text.encode()).hexdigest()
        documents.append(
            dict(
                source_id=source,
                raw_sha256=hashlib.sha256(raw).hexdigest(),
                raw_size=len(raw),
                version_sha256=digest,
                normalized_text=text,
                chunks=_chunks(source, text, digest),
            )
        )
    return validate_documents(documents)


class _BoundIndex(IndexRepository):
    def __init__(self, dsn, connection):
        super().__init__(dsn)
        self._connection = connection

    @contextmanager
    def _transaction(self):
        # Only the owning ImportRepository context may commit or roll back.
        yield self._connection


_JOIN = (
    "SELECT t.*,j.owner_id,j.scope_id,j.profile_id,j.base_data_revision,j.base_index_revision,"
    "j.input_metadata,j.payload,j.result_generation_id,j.result_index_revision,j.error_code "
    "FROM vka_queue.tasks t JOIN vka_queue.import_jobs j ON j.task_id=t.id "
)


class ImportRepository(QueueRepository):
    def migrate(self):
        IndexRepository(self._dsn).migrate()
        super().migrate()

    @staticmethod
    def _versions(conn, owner, scope):
        row = conn.execute(
            "SELECT data_revision,index_revision FROM vka_vector.scopes "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, scope),
        ).fetchone()
        return (row["data_revision"], row["index_revision"]) if row else (0, 0)

    def _public(self, conn, row):
        if row is None:
            return None
        current = False
        if row["result_generation_id"]:
            current = (
                conn.execute(
                    "SELECT 1 FROM vka_vector.generations g JOIN vka_vector.scopes s "
                    "ON s.owner_id=g.owner_id AND s.scope_id=g.scope_id "
                    "WHERE g.generation_id=%s AND g.state='active' "
                    "AND s.active_generation_id=g.generation_id "
                    "AND s.data_revision=g.built_data_revision AND s.index_revision=%s",
                    (row["result_generation_id"], row["result_index_revision"]),
                ).fetchone()
                is not None
            )
        return dict(
            task_id=str(row["id"]),
            state=row["state"],
            attempts=row["attempts"],
            owner_id=row["owner_id"],
            scope_id=row["scope_id"],
            profile_id=row["profile_id"],
            base_data_revision=row["base_data_revision"],
            base_index_revision=row["base_index_revision"],
            result_generation_id=str(row["result_generation_id"])
            if row["result_generation_id"]
            else None,
            result_index_revision=row["result_index_revision"],
            result_current=current,
            error_code=row["error_code"],
            inputs=row["input_metadata"],
        )

    def submit(self, owner_id, scope_id, documents, key):
        owner, scope, key = map(_identifier, (owner_id, scope_id, key))
        documents = validate_documents(documents)
        canonical = [
            {k: v for k, v in d.items() if k not in ("raw_sha256", "raw_size")} for d in documents
        ]
        fingerprint = _hash(
            {"documents": canonical, "profile": import_profile().model_dump(), "chunker": CHUNKER}
        )
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            existing = conn.execute(
                "SELECT task_id,request_sha256 FROM vka_queue.import_jobs "
                "WHERE owner_id=%s AND scope_id=%s AND user_key=%s",
                (owner, scope, key),
            ).fetchone()
            if existing:
                if existing["request_sha256"] != fingerprint:
                    raise ValueError("idempotency request differs")
                return self._public(
                    conn, conn.execute(_JOIN + "WHERE t.id=%s", (existing["task_id"],)).fetchone()
                )
            sources = conn.execute(
                "SELECT s.source_id,s.deleted,v.version_sha256 FROM vka_vector.sources s "
                "LEFT JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
                "WHERE s.owner_id=%s AND s.scope_id=%s",
                (owner, scope),
            ).fetchall()
            by_source = {s["source_id"]: s for s in sources}
            supplied = {d["source_id"] for d in documents}
            required = {s["source_id"] for s in sources if not s["deleted"] and s["version_sha256"]}
            if not required <= supplied or any(
                by_source[s]["deleted"] for s in supplied & by_source.keys()
            ):
                raise ImportJobError("snapshot_stale")
            pending = conn.execute(
                "SELECT count(*) AS n FROM vka_queue.import_jobs j "
                "JOIN vka_queue.tasks t ON t.id=j.task_id "
                "WHERE j.owner_id=%s AND j.scope_id=%s AND t.state IN ('queued','running')",
                (owner, scope),
            ).fetchone()["n"]
            if pending >= 4:
                raise ImportJobError("pending_limit")
            data_rev, index_rev = self._versions(conn, owner, scope)
            metadata = [
                {k: d[k] for k in ("source_id", "raw_sha256", "raw_size", "version_sha256")}
                for d in documents
            ]
            expected = {
                d["source_id"]: by_source.get(d["source_id"], {}).get("version_sha256")
                for d in documents
            }
            task = conn.execute(
                "INSERT INTO vka_queue.tasks"
                "(id,key,kind,state,max_attempts,deadline_seconds,deadline_at) "
                "VALUES (%s,%s,'txt_import','queued',3,600,"
                "clock_timestamp()+interval '600 seconds') RETURNING *",
                (uuid4(), "txt:" + _hash([owner, scope, key])),
            ).fetchone()
            conn.execute(
                "INSERT INTO vka_queue.import_jobs"
                "(task_id,owner_id,scope_id,user_key,request_sha256,"
                "profile_id,base_data_revision,base_index_revision,input_metadata,payload) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    task["id"],
                    owner,
                    scope,
                    key,
                    fingerprint,
                    PROFILE,
                    data_rev,
                    index_rev,
                    Jsonb(metadata),
                    Jsonb({"documents": documents, "expected": expected}),
                ),
            )
            self._event(conn, task)
            return self._public(
                conn, conn.execute(_JOIN + "WHERE t.id=%s", (task["id"],)).fetchone()
            )

    def get_import(self, owner_id, scope_id, task_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = conn.execute(
                _JOIN + "WHERE t.id=%s AND j.owner_id=%s AND j.scope_id=%s",
                (_generation_id(task_id), owner, scope),
            ).fetchone()
            return self._public(conn, row)

    def cancel_import(self, owner_id, scope_id, task_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = conn.execute(
                _JOIN + "WHERE t.id=%s AND j.owner_id=%s AND j.scope_id=%s FOR UPDATE OF t",
                (_generation_id(task_id), owner, scope),
            ).fetchone()
            if not row or row["state"] not in ("queued", "running", "cancelled"):
                return False
            if row["state"] != "cancelled":
                self._terminal(conn, row, "cancelled")
            return True

    def get_import_by_key(self, owner_id, scope_id, key):
        owner, scope, key = map(_identifier, (owner_id, scope_id, key))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = conn.execute(
                _JOIN + "WHERE j.owner_id=%s AND j.scope_id=%s AND j.user_key=%s",
                (owner, scope, key),
            ).fetchone()
            return self._public(conn, row)

    def claim_import(self, worker_id):
        return self.claim(worker_id, 30, kind="txt_import")

    def recover_imports(self):
        return self.recover_expired(kind="txt_import")

    @staticmethod
    def _live(conn, row, token):
        # _collection_guard captures this immutable deadline under the same scope
        # lock. Natural grant expiry must be part of the *last* lease SQL too;
        # checking it in a previous SQL leaves a clock gap before commit.
        expires = row["lease_expires_at"]
        if row.get("_source_authorization_expires_at") is not None:
            expires = min(expires, row["_source_authorization_expires_at"])
        return (
            row["state"] == "running"
            and row["lease_token"] == token
            and conn.execute(
                "SELECT clock_timestamp()<%s AND clock_timestamp()<%s AS live",
                (expires, row["deadline_at"]),
            ).fetchone()["live"]
        )

    def _locked(self, conn, task_id, token):
        task_id, token = _generation_id(task_id), _generation_id(token)
        context = conn.execute(
            "SELECT owner_id,scope_id FROM vka_queue.import_jobs WHERE task_id=%s", (task_id,)
        ).fetchone()
        if context is None:
            raise ImportJobError("lease_lost")
        IndexRepository._lock_scope(conn, context["owner_id"], context["scope_id"])
        row = conn.execute(_JOIN + "WHERE t.id=%s FOR UPDATE OF t", (task_id,)).fetchone()
        if not self._live(conn, row, token):
            raise ImportJobError("lease_lost")
        return row

    def _snapshot(self, conn, row):
        if self._versions(conn, row["owner_id"], row["scope_id"]) != (
            row["base_data_revision"],
            row["base_index_revision"],
        ):
            raise ImportJobError("snapshot_stale")
        self._collection_guard(conn, row)

    @staticmethod
    def _collection_guard(conn, row):
        # A prepared source batch remains subject to the same collection grant.
        # This is checked before encoding, at heartbeats and again inside publication.
        grant = conn.execute(
            "SELECT p.expires_at,r.network,(t.state<>'succeeded' "
            "OR p.revision<>r.policy_revision OR (r.network AND "
            "(p.mode<>'progressive' OR p.expires_at<=clock_timestamp()))) AS invalid "
            "FROM vka_source.runs r "
            "JOIN vka_source.policies p USING(owner_id,scope_id) "
            "JOIN vka_queue.tasks t ON t.id=r.task_id "
            "WHERE r.result_import_id=%s",
            (row["id"],),
        ).fetchone()
        if grant and grant["invalid"]:
            raise ImportJobError("snapshot_stale")
        row["_source_authorization_expires_at"] = (
            grant["expires_at"] if grant and grant["network"] else None
        )

    def payload(self, task_id, token):
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            self._snapshot(conn, row)
            payload = row["payload"]
            if not payload:
                raise ImportJobError("input_invalid")
            validate_documents(payload["documents"])
            return payload

    def heartbeat(self, task_id, token):
        try:
            with self._transaction() as conn:
                row = self._locked(conn, task_id, token)
                try:
                    self._snapshot(conn, row)
                except ImportJobError:
                    self._terminal(conn, row, "failed", "snapshot_stale")
                    if not self._live(conn, row, _generation_id(token)):
                        raise ImportJobError("lease_lost")
                    return False
                changed = conn.execute(
                    "UPDATE vka_queue.tasks SET "
                    "lease_expires_at=clock_timestamp()+interval '30 seconds',"
                    "updated_at=clock_timestamp() WHERE id=%s "
                    "AND lease_expires_at>clock_timestamp() "
                    "AND deadline_at>clock_timestamp() RETURNING *",
                    (row["id"],),
                ).fetchone()
                return changed is not None
        except ImportJobError as exc:
            if exc.code == "lease_lost":
                return False
            raise

    def _terminal(self, conn, row, state, code=None):
        if code:
            conn.execute(
                "UPDATE vka_queue.import_jobs SET error_code=%s WHERE task_id=%s", (code, row["id"])
            )
        changed = conn.execute(
            "UPDATE vka_queue.tasks SET state=%s,"
            "lease_token=NULL,lease_expires_at=NULL,worker_id=NULL,"
            "updated_at=clock_timestamp() WHERE id=%s RETURNING *",
            (state, row["id"]),
        ).fetchone()
        self._event(conn, changed)

    def fail_import(self, task_id, token, code):
        if code not in ERROR_CODES:
            raise ValueError("invalid import error code")
        try:
            with self._transaction() as conn:
                row = self._locked(conn, task_id, token)
                self._terminal(conn, row, "failed", code)
                if not self._live(conn, row, _generation_id(token)):
                    raise ImportJobError("lease_lost")
                return True
        except ImportJobError as exc:
            if exc.code == "lease_lost":
                return False
            raise

    def publish(self, task_id, token, vectors, *, stop=None):
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            if stop is not None and stop.is_set():
                raise ImportJobError("stopped")
            self._snapshot(conn, row)
            payload = row["payload"]
            if not payload:
                raise ImportJobError("input_invalid")
            documents = validate_documents(payload["documents"])
            if not isinstance(vectors, list) or len(vectors) != sum(
                len(d["chunks"]) for d in documents
            ):
                raise ValueError("encoded chunk count mismatch")
            vectors = iter([_vector(v) for v in vectors])
            inputs = [
                dict(
                    source_id=d["source_id"],
                    normalized_text=d["normalized_text"],
                    version_sha256=d["version_sha256"],
                    chunker_id=CHUNKER,
                    expected_current_sha256=payload["expected"][d["source_id"]],
                    chunks=[dict(c, vector=next(vectors)) for c in d["chunks"]],
                )
                for d in documents
            ]
            index = _BoundIndex(self._dsn, conn)
            generation = index.ingest(
                row["owner_id"],
                row["scope_id"],
                import_profile(),
                inputs,
                "import:" + str(row["id"]),
            )
            result = index.activate(
                row["owner_id"],
                row["scope_id"],
                generation["generation_id"],
                PROFILE,
                row["base_index_revision"],
            )
            conn.execute(
                "UPDATE vka_queue.import_jobs SET result_generation_id=%s,result_index_revision=%s "
                "WHERE task_id=%s",
                (generation["generation_id"], result["index_revision"], row["id"]),
            )
            self._terminal(conn, row, "succeeded")
            receipt = self._public(
                conn, conn.execute(_JOIN + "WHERE t.id=%s", (row["id"],)).fetchone()
            )
            if stop is not None and stop.is_set():
                raise ImportJobError("stopped")
            # row retains the original token/deadlines even after terminal UPDATE clears them.
            self._collection_guard(conn, row)
            if not self._live(conn, row, _generation_id(token)):
                raise ImportJobError("lease_lost")
            if stop is not None and stop.is_set():
                raise ImportJobError("stopped")
            return receipt
