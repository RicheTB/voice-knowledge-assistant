"""Bounded workspace metadata, never a second source of task or index truth."""

import unicodedata
from contextlib import contextmanager

from psycopg.types.json import Jsonb

from vka_core.import_jobs import MAX_IMPORT_BYTES, ImportRepository, _hash, documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError, _integer
from vka_core.source_jobs import _hosts
from vka_core.vector_store import _digest, _identifier


class _ConnectedImports(ImportRepository):
    def __init__(self, dsn, connection):
        super().__init__(dsn)
        self.connection = connection

    @contextmanager
    def _transaction(self):
        yield self.connection


class WorkspaceError(QueueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def topic_name(value):
    if not isinstance(value, str):
        raise ValueError("invalid topic name")
    value = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(value) <= 80 or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("invalid topic name")
    return value


_CATALOGUE = """
WITH topics AS (
    SELECT scope_id FROM vka_vector.scopes WHERE owner_id=%s AND NOT privacy_purged
    UNION SELECT i.scope_id FROM vka_queue.import_jobs i
    LEFT JOIN vka_vector.scopes s ON s.owner_id=i.owner_id AND s.scope_id=i.scope_id
    WHERE i.owner_id=%s AND NOT COALESCE(s.privacy_purged,false)
), page AS (
    SELECT scope_id FROM topics WHERE scope_id COLLATE "C" > %s COLLATE "C"
    ORDER BY scope_id COLLATE "C" LIMIT 51
)
SELECT p.scope_id AS topic_id,COALESCE(l.name,p.scope_id) AS name,
    (SELECT count(*) FROM vka_vector.sources src
     WHERE src.owner_id=%s AND src.scope_id=p.scope_id AND NOT src.deleted
           AND src.current_version_id IS NOT NULL) AS source_count,
    COALESCE(g.state='active' AND g.built_data_revision=s.data_revision,false) AS indexed
FROM page p
LEFT JOIN vka_vector.scopes s ON s.owner_id=%s AND s.scope_id=p.scope_id
LEFT JOIN vka_vector.topic_labels l ON l.owner_id=s.owner_id AND l.scope_id=s.scope_id
LEFT JOIN vka_vector.generations g ON g.generation_id=s.active_generation_id
ORDER BY p.scope_id COLLATE "C"
"""


class WorkspaceRepository(ImportRepository):
    @staticmethod
    def _removal_key(owner, scope, source, version):
        return "remove-" + _hash([owner, scope, source, version])

    @staticmethod
    def _removal_source(conn, owner, scope, source, version):
        row = conn.execute(
            "SELECT s.deleted,v.version_sha256 FROM vka_vector.sources s "
            "JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
            "WHERE s.owner_id=%s AND s.scope_id=%s AND s.source_id=%s",
            (owner, scope, source),
        ).fetchone()
        if row is None:
            raise WorkspaceError("not_found")
        if row["version_sha256"] != version:
            raise WorkspaceError("version_conflict")
        return row

    @staticmethod
    def _remaining(conn, owner, scope):
        return conn.execute(
            "SELECT count(*) AS n,COALESCE(sum(octet_length(v.normalized_text)),0) AS bytes "
            "FROM vka_vector.sources s JOIN vka_vector.versions v "
            "ON v.version_id=s.current_version_id "
            "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted",
            (owner, scope),
        ).fetchone()

    def _removal_receipt(self, conn, owner, scope, source, version, row):
        index = None
        state = "unchanged"
        if row["deleted"]:
            removal = conn.execute(
                "SELECT task_id FROM vka_queue.source_removals "
                "WHERE owner_id=%s AND scope_id=%s AND source_id=%s AND version_sha256=%s",
                (owner, scope, source, version),
            ).fetchone()
            if removal and removal["task_id"]:
                index = _ConnectedImports(self._dsn, conn).get_import(
                    owner, scope, str(removal["task_id"])
                )
            if self._remaining(conn, owner, scope)["n"] == 0:
                state = "empty"
            elif index is None:
                state = "rebuild_required"
            elif index["state"] in {"queued", "running"}:
                state = "rebuilding"
            elif index["state"] == "succeeded":
                state = "ready" if index["result_current"] else "stale"
            else:
                state = index["state"]
        return dict(
            source_id=source,
            version_sha256=version,
            removed=row["deleted"],
            retention="audit_retained",
            index_state=state,
            index=index,
        )

    def source_removal(self, owner_id, scope_id, source_id, version_sha256):
        owner, scope, source = map(_identifier, (owner_id, scope_id, source_id))
        version = _digest(version_sha256)
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = self._removal_source(conn, owner, scope, source, version)
            return self._removal_receipt(conn, owner, scope, source, version, row)

    def remove_source(self, owner_id, scope_id, source_id, expected_version_sha256):
        """Logical removal plus bounded remaining-snapshot rebuild, one transaction.

        This preserves audit/backup content. It is not the privacy purge API.
        Replaying the exact source/version never cancels or enqueues work again.
        """
        owner, scope, source = map(_identifier, (owner_id, scope_id, source_id))
        version = _digest(expected_version_sha256)
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = self._removal_source(conn, owner, scope, source, version)
            if row["deleted"]:
                return self._removal_receipt(conn, owner, scope, source, version, row)
            conn.execute(
                "UPDATE vka_vector.sources SET deleted=true "
                "WHERE owner_id=%s AND scope_id=%s AND source_id=%s",
                (owner, scope, source),
            )
            conn.execute(
                "INSERT INTO vka_queue.source_removals "
                "(owner_id,scope_id,source_id,version_sha256) VALUES (%s,%s,%s,%s)",
                (owner, scope, source, version),
            )
            # Every pending snapshot of this scope is now obsolete. Cancel under
            # the same scope lock, with the existing terminal cleanup/outbox path.
            pending = conn.execute(
                "SELECT t.* FROM vka_queue.tasks t WHERE t.state IN ('queued','running') "
                "AND t.id IN (SELECT task_id FROM vka_queue.import_jobs "
                "WHERE owner_id=%s AND scope_id=%s UNION SELECT task_id FROM vka_source.runs "
                "WHERE owner_id=%s AND scope_id=%s) ORDER BY t.id FOR UPDATE OF t",
                (owner, scope, owner, scope),
            ).fetchall()
            for task in pending:
                self._terminal(conn, task, "cancelled")
            remaining = self._remaining(conn, owner, scope)
            if 0 < remaining["n"] <= 16 and remaining["bytes"] <= MAX_IMPORT_BYTES:
                rows = conn.execute(
                    "SELECT s.source_id,v.normalized_text FROM vka_vector.sources s "
                    "JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
                    "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
                    "ORDER BY s.source_id LIMIT 16",
                    (owner, scope),
                ).fetchall()
                try:
                    documents = documents_from_bytes(
                        [
                            {
                                "source_id": r["source_id"],
                                "raw": r["normalized_text"].encode("utf-8"),
                            }
                            for r in rows
                        ]
                    )
                except ValueError:
                    # Removal is valid even when legacy facts exceed current
                    # chunking limits. Surface rebuild_required, never undo it.
                    documents = None
                if documents:
                    imports = _ConnectedImports(self._dsn, conn)
                    key = self._removal_key(owner, scope, source, version)
                    # Older clients/CLI may use any key. Never adopt their job,
                    # or let a fingerprint collision roll back this removal.
                    # Scope locking makes this lookup + submit atomic.
                    if imports.get_import_by_key(owner, scope, key) is None:
                        job = imports.submit(owner, scope, documents, key)
                        conn.execute(
                            "UPDATE vka_queue.source_removals SET task_id=%s "
                            "WHERE owner_id=%s AND scope_id=%s AND source_id=%s "
                            "AND version_sha256=%s",
                            (job["task_id"], owner, scope, source, version),
                        )
            return self._removal_receipt(conn, owner, scope, source, version, {"deleted": True})

    @staticmethod
    def _exists(conn, owner, scope):
        return (
            conn.execute(
                "SELECT 1 FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s "
                "UNION ALL SELECT 1 FROM vka_queue.import_jobs "
                "WHERE owner_id=%s AND scope_id=%s LIMIT 1",
                (owner, scope, owner, scope),
            ).fetchone()
            is not None
        )

    def topics(self, owner_id, after=None):
        owner = _identifier(owner_id)
        after = "" if after is None else _identifier(after)
        with self._transaction() as conn:
            rows = conn.execute(_CATALOGUE, (owner, owner, after, owner, owner)).fetchall()
            return {
                "topics": rows[:50],
                "next_after": rows[49]["topic_id"] if len(rows) > 50 else None,
            }

    def create_topic(
        self,
        owner_id,
        scope_id,
        name,
        *,
        collection_mode="local_only",
        allowed_hosts=None,
        ttl_seconds=None,
        consent=False,
    ):
        owner, scope = map(_identifier, (owner_id, scope_id))
        name = topic_name(name)
        if collection_mode == "progressive":
            if consent is not True:
                raise ValueError("progressive policy requires consent")
            hosts = _hosts(allowed_hosts)
            _integer(ttl_seconds, "policy duration", maximum=86400)
        elif collection_mode == "local_only":
            if consent is not False or allowed_hosts is not None or ttl_seconds is not None:
                raise ValueError("local policy cannot authorize network")
            hosts = []
        else:
            raise ValueError("invalid collection mode")
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            # An import-only legacy topic also counts as an existing workspace.
            existing_topic = self._exists(conn, owner, scope)
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                (owner, scope),
            )
            conn.execute(
                "INSERT INTO vka_vector.topic_labels(owner_id,scope_id,name) VALUES (%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (owner, scope, name),
            )
            saved = conn.execute(
                "SELECT name FROM vka_vector.topic_labels WHERE owner_id=%s AND scope_id=%s",
                (owner, scope),
            ).fetchone()["name"]
            if saved != name:
                raise WorkspaceError("topic_conflict")
            if not existing_topic:
                conn.execute(
                    "INSERT INTO vka_source.policies "
                    "(owner_id,scope_id,revision,mode,allowed_hosts,expires_at) "
                    "VALUES (%s,%s,1,%s,%s,clock_timestamp() + %s * interval '1 second')",
                    (owner, scope, collection_mode, Jsonb(hosts), ttl_seconds),
                )
            row = conn.execute(
                "SELECT s.scope_id AS topic_id,l.name,"
                "(SELECT count(*) FROM vka_vector.sources src WHERE src.owner_id=s.owner_id "
                "AND src.scope_id=s.scope_id AND NOT src.deleted "
                "AND src.current_version_id IS NOT NULL) AS source_count,"
                "COALESCE(g.state='active' AND g.built_data_revision=s.data_revision,"
                "false) AS indexed "
                "FROM vka_vector.scopes s JOIN vka_vector.topic_labels l USING(owner_id,scope_id) "
                "LEFT JOIN vka_vector.generations g ON g.generation_id=s.active_generation_id "
                "WHERE s.owner_id=%s AND s.scope_id=%s",
                (owner, scope),
            ).fetchone()
            return {"topic": row}

    def sources(self, owner_id, scope_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            if not self._exists(conn, owner, scope):
                raise WorkspaceError("not_found")
            rows = conn.execute(
                "SELECT s.source_id,v.version_sha256,char_length(v.normalized_text) AS char_count "
                "FROM vka_vector.sources s JOIN vka_vector.versions v "
                "ON v.version_id=s.current_version_id "
                "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted "
                'ORDER BY s.source_id COLLATE "C" LIMIT 51',
                (owner, scope),
            ).fetchall()
            return {"sources": rows[:50], "has_more": len(rows) > 50}

    def jobs(self, owner_id, scope_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            if not self._exists(conn, owner, scope):
                raise WorkspaceError("not_found")
            # Do not read payload/lease secrets even internally for the listing.
            rows = conn.execute(
                "SELECT t.id,t.state,t.attempts,j.owner_id,j.scope_id,j.profile_id,"
                "j.base_data_revision,j.base_index_revision,j.input_metadata,"
                "j.result_generation_id,j.result_index_revision,j.error_code "
                "FROM vka_queue.import_jobs j JOIN vka_queue.tasks t ON t.id=j.task_id "
                "WHERE j.owner_id=%s AND j.scope_id=%s "
                "ORDER BY t.created_at DESC,t.id DESC LIMIT 21",
                (owner, scope),
            ).fetchall()
            return {
                "jobs": [self._public(conn, row) for row in rows[:20]],
                "has_more": len(rows) > 20,
            }
