"""Bounded workspace metadata, never a second source of task or index truth."""

import unicodedata

from vka_core.import_jobs import ImportRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError
from vka_core.vector_store import _identifier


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
    SELECT scope_id FROM vka_vector.scopes WHERE owner_id=%s
    UNION SELECT scope_id FROM vka_queue.import_jobs WHERE owner_id=%s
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
    def _exists(conn, owner, scope):
        if not conn.execute(
            "SELECT 1 FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s "
            "UNION ALL SELECT 1 FROM vka_queue.import_jobs "
            "WHERE owner_id=%s AND scope_id=%s LIMIT 1",
            (owner, scope, owner, scope),
        ).fetchone():
            raise WorkspaceError("not_found")

    def topics(self, owner_id, after=None):
        owner = _identifier(owner_id)
        after = "" if after is None else _identifier(after)
        with self._transaction() as conn:
            rows = conn.execute(_CATALOGUE, (owner, owner, after, owner, owner)).fetchall()
            return {
                "topics": rows[:50],
                "next_after": rows[49]["topic_id"] if len(rows) > 50 else None,
            }

    def create_topic(self, owner_id, scope_id, name):
        owner, scope = map(_identifier, (owner_id, scope_id))
        name = topic_name(name)
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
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
            self._exists(conn, owner, scope)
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
            self._exists(conn, owner, scope)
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
