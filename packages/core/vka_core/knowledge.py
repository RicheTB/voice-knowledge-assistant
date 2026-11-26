"""Topic-scoped human review of explicit, source-bound relation candidates."""

from datetime import datetime, timezone
from uuid import uuid4

from vka_core.chat_store import ChatError, ChatRepository, _identifier, _number, _uuid

MAX_KNOWLEDGE_PROPOSALS = 500


def _time(value):
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ChatError("invalid_request")
    return value.astimezone(timezone.utc)


def _time_text(value):
    return value.isoformat().replace("+00:00", "Z") if value is not None else None


class KnowledgeProposalRepository(ChatRepository):
    """Persists review state separately from memory and checks source freshness."""

    @staticmethod
    def _current_generation(conn, owner, topic, scope):
        row = conn.execute(
            "SELECT generation_id FROM vka_vector.generations "
            "WHERE owner_id=%s AND scope_id=%s AND state='active' "
            "AND built_data_revision=%s AND relations_ready",
            (owner, topic, scope["data_revision"]),
        ).fetchone()
        if row is None:
            raise ChatError("index_not_ready")
        return row["generation_id"]

    def import_current_relations(self, owner_id, topic_id):
        owner, topic = _identifier(owner_id), _identifier(topic_id)
        with self._transaction() as conn:
            self._owner(conn, owner)
            scope = self._scope(conn, owner, topic)
            generation = self._current_generation(conn, owner, topic, scope)
            facts = conn.execute(
                "SELECT f.source_id,f.version_sha256,f.chunk_id,f.start_offset,f.end_offset,"
                "f.subject,f.predicate,f.object,f.quote FROM vka_vector.relation_facts f "
                "JOIN vka_vector.sources s ON s.owner_id=f.owner_id AND s.scope_id=f.scope_id "
                "AND s.source_id=f.source_id "
                "JOIN vka_vector.versions v ON v.owner_id=s.owner_id AND v.scope_id=s.scope_id "
                "AND v.source_id=s.source_id AND v.version_id=s.current_version_id "
                "JOIN vka_vector.chunks c ON c.chunk_id=f.chunk_id "
                "WHERE f.owner_id=%s AND f.scope_id=%s AND f.generation_id=%s "
                "AND NOT s.deleted AND v.version_sha256=f.version_sha256 "
                "AND f.start_offset>=c.start_offset AND f.end_offset<=c.end_offset "
                "AND f.end_offset-f.start_offset=char_length(f.quote) "
                "AND substring(c.text FROM f.start_offset-c.start_offset+1 "
                "FOR f.end_offset-f.start_offset)=f.quote "
                'ORDER BY f.source_id COLLATE "C",f.version_sha256,f.start_offset,f.end_offset '
                "LIMIT %s",
                (owner, topic, generation, MAX_KNOWLEDGE_PROPOSALS + 1),
            ).fetchall()
            if len(facts) > MAX_KNOWLEDGE_PROPOSALS:
                raise ChatError("knowledge_proposal_limit")
            total_rows = conn.execute(
                "SELECT count(*) AS proposal_count FROM vka_chat.knowledge_proposals "
                "WHERE owner_id=%s AND topic_id=%s",
                (owner, topic),
            ).fetchone()["proposal_count"]
            current_rows = conn.execute(
                "SELECT source_id,version_sha256,start_offset,end_offset "
                "FROM vka_chat.knowledge_proposals "
                "WHERE owner_id=%s AND topic_id=%s AND generation_id=%s",
                (owner, topic, generation),
            ).fetchall()
            current_keys = {
                (row["source_id"], row["version_sha256"], row["start_offset"], row["end_offset"])
                for row in current_rows
            }
            new_count = sum(
                (
                    fact["source_id"],
                    fact["version_sha256"],
                    fact["start_offset"],
                    fact["end_offset"],
                )
                not in current_keys
                for fact in facts
            )
            if total_rows + new_count > MAX_KNOWLEDGE_PROPOSALS:
                raise ChatError("knowledge_proposal_limit")
            created = 0
            for fact in facts:
                inserted = conn.execute(
                    "INSERT INTO vka_chat.knowledge_proposals "
                    "(owner_id,topic_id,proposal_id,generation_id,source_id,version_sha256,"
                    "chunk_id,start_offset,end_offset,subject,predicate,object,quote,status) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending') "
                    "ON CONFLICT (owner_id,topic_id,generation_id,source_id,version_sha256,"
                    "start_offset,end_offset) "
                    "DO NOTHING RETURNING proposal_id",
                    (
                        owner,
                        topic,
                        uuid4(),
                        generation,
                        fact["source_id"],
                        fact["version_sha256"],
                        fact["chunk_id"],
                        fact["start_offset"],
                        fact["end_offset"],
                        fact["subject"],
                        fact["predicate"],
                        fact["object"],
                        fact["quote"],
                    ),
                ).fetchone()
                created += inserted is not None
            return {"created_count": created, "existing_count": len(facts) - created}

    @staticmethod
    def _evidence_current(row):
        return bool(row["generation_current"] and row["source_current"] and row["quote_current"])

    @staticmethod
    def _proposal_query(conn, owner, topic):
        return conn.execute(
            "SELECT p.*, "
            "EXISTS (SELECT 1 FROM vka_vector.generations g "
            "JOIN vka_vector.scopes current_scope ON current_scope.owner_id=g.owner_id "
            "AND current_scope.scope_id=g.scope_id "
            "WHERE g.owner_id=p.owner_id AND g.scope_id=p.topic_id "
            "AND g.generation_id=p.generation_id AND g.state='active' "
            "AND g.relations_ready AND g.built_data_revision=current_scope.data_revision) "
            "AS generation_current, "
            "(NOT COALESCE(s.deleted,true) AND "
            "v.version_sha256=p.version_sha256) AS source_current, "
            "(substring(v.normalized_text FROM p.start_offset+1 "
            "FOR p.end_offset-p.start_offset)=p.quote) AS quote_current "
            "FROM vka_chat.knowledge_proposals p "
            "LEFT JOIN vka_vector.sources s ON s.owner_id=p.owner_id AND s.scope_id=p.topic_id "
            "AND s.source_id=p.source_id "
            "LEFT JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
            "WHERE p.owner_id=%s AND p.topic_id=%s "
            "ORDER BY p.created_at,p.proposal_id LIMIT %s",
            (owner, topic, MAX_KNOWLEDGE_PROPOSALS + 1),
        ).fetchall()

    @classmethod
    def _public(cls, row, conflicts_with=()):
        return {
            "proposal_id": str(row["proposal_id"]),
            "topic_id": row["topic_id"],
            "generation_id": str(row["generation_id"]),
            "source_id": row["source_id"],
            "version_sha256": row["version_sha256"],
            "chunk_id": row["chunk_id"],
            "start": row["start_offset"],
            "end": row["end_offset"],
            "subject": row["subject"],
            "predicate": row["predicate"],
            "object": row["object"],
            "quote": row["quote"],
            "valid_from": _time_text(row["valid_from"]),
            "valid_until": _time_text(row["valid_until"]),
            "status": row["status"],
            "version": row["version"],
            "evidence_current": cls._evidence_current(row),
            "conflicts_with": list(conflicts_with),
            "created_at": _time_text(row["created_at"]),
            "reviewed_at": _time_text(row["reviewed_at"]),
        }

    @staticmethod
    def _overlap(first, second):
        if first["valid_until"] and second["valid_from"]:
            if first["valid_until"] <= second["valid_from"]:
                return False
        if second["valid_until"] and first["valid_from"]:
            if second["valid_until"] <= first["valid_from"]:
                return False
        return True

    def list_proposals(self, owner_id, topic_id):
        owner, topic = _identifier(owner_id), _identifier(topic_id)
        with self._transaction() as conn:
            self._owner(conn, owner)
            self._scope(conn, owner, topic)
            rows = self._proposal_query(conn, owner, topic)
            if len(rows) > MAX_KNOWLEDGE_PROPOSALS:
                raise ChatError("knowledge_proposal_limit")
            public = [self._public(row) for row in rows]
            row_by_id = {str(row["proposal_id"]): row for row in rows}
            public_by_id = {item["proposal_id"]: item for item in public}
            for item in public:
                row = row_by_id[item["proposal_id"]]
                if item["status"] == "rejected" or not item["evidence_current"]:
                    continue
                item["conflicts_with"] = sorted(
                    other_id
                    for other_id, other in public_by_id.items()
                    if other_id != item["proposal_id"]
                    and other["status"] in ("pending", "accepted")
                    and other["evidence_current"]
                    and (other["subject"], other["predicate"])
                    == (item["subject"], item["predicate"])
                    and other["object"] != item["object"]
                    and self._overlap(row, row_by_id[other_id])
                )
            return {"topic_id": topic, "proposals": public}

    def review_proposal(
        self,
        owner_id,
        topic_id,
        proposal_id,
        decision,
        expected_version,
        valid_from=None,
        valid_until=None,
    ):
        owner, topic, proposal = (
            _identifier(owner_id),
            _identifier(topic_id),
            _uuid(proposal_id),
        )
        if decision not in ("accepted", "rejected"):
            raise ChatError("invalid_request")
        expected = _number(expected_version, low=1)
        start, end = _time(valid_from), _time(valid_until)
        if start is not None and end is not None and start >= end:
            raise ChatError("invalid_request")
        with self._transaction() as conn:
            self._owner(conn, owner)
            self._scope(conn, owner, topic)
            row = conn.execute(
                "SELECT p.*, "
                "EXISTS (SELECT 1 FROM vka_vector.generations g "
                "JOIN vka_vector.scopes current_scope ON current_scope.owner_id=g.owner_id "
                "AND current_scope.scope_id=g.scope_id "
                "WHERE g.owner_id=p.owner_id AND g.scope_id=p.topic_id "
                "AND g.generation_id=p.generation_id AND g.state='active' "
                "AND g.relations_ready AND g.built_data_revision=current_scope.data_revision) "
                "AS generation_current, "
                "(NOT COALESCE(s.deleted,true) AND "
                "v.version_sha256=p.version_sha256) AS source_current, "
                "(substring(v.normalized_text FROM p.start_offset+1 "
                "FOR p.end_offset-p.start_offset)=p.quote) AS quote_current "
                "FROM vka_chat.knowledge_proposals p "
                "LEFT JOIN vka_vector.sources s ON s.owner_id=p.owner_id AND s.scope_id=p.topic_id "
                "AND s.source_id=p.source_id "
                "LEFT JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
                "WHERE p.owner_id=%s AND p.topic_id=%s AND p.proposal_id=%s FOR UPDATE OF p",
                (owner, topic, proposal),
            ).fetchone()
            if row is None:
                raise ChatError("not_found")
            if (
                row["status"] == decision
                and row["version"] == expected + 1
                and row["valid_from"] == start
                and row["valid_until"] == end
            ):
                return {
                    "proposal_id": str(proposal),
                    "status": decision,
                    "version": row["version"],
                }
            if row["status"] != "pending" or row["version"] != expected:
                raise ChatError("version_conflict")
            if decision == "accepted" and not self._evidence_current(row):
                raise ChatError("stale_evidence")
            updated = conn.execute(
                "UPDATE vka_chat.knowledge_proposals SET status=%s,version=version+1,"
                "valid_from=%s,valid_until=%s,reviewed_at=clock_timestamp() "
                "WHERE owner_id=%s AND topic_id=%s AND proposal_id=%s AND version=%s "
                "RETURNING version",
                (decision, start, end, owner, topic, proposal, expected),
            ).fetchone()
            if updated is None:
                raise ChatError("version_conflict")
            return {"proposal_id": str(proposal), "status": decision, "version": updated["version"]}
