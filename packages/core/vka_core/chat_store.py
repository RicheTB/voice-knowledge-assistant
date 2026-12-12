"""Explicit, transactional chat persistence. No model calls or automatic migrations.

Lock order is owner context, vector scope (when needed), conversation, response.
Full history is audit data; only successful, current-version rounds enter context.
"""

import json
import re
import unicodedata
from collections.abc import Mapping
from contextlib import contextmanager
from hashlib import sha256
from importlib.resources import files
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from vka_core.chat_contracts import AnswerError, display_answer_text, validate_evidence_assessment
from vka_core.conversation_digest import (
    KIND,
    MAX_SUMMARY_BYTES,
    OLDER_ROUNDS,
    RECENT_ROUNDS,
    encoded_size,
    excerpts,
)
from vka_core.queue import QueueError, QueueRepository
from vka_core.vector_store import VectorRepository, _canonical

MAX_RESULT_BYTES = 32768
MAX_MEMORIES = 100
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_ERRORS = frozenset(
    {
        "invalid_request",
        "operation_failed",
        "not_found",
        "conversation_conflict",
        "conversation_busy",
        "idempotency_conflict",
        "version_conflict",
        "memory_deleted",
        "memory_limit",
        "index_not_ready",
        "knowledge_proposal_limit",
        "stale_evidence",
        "migration_missing",
        "migration_unknown",
        "migration_checksum",
        "migration_unrecognized",
    }
)
_PUBLIC_RESPONSE = (
    "response_id",
    "conversation_id",
    "topic_id",
    "state",
    "question",
    "result",
    "error_code",
    "created_at",
    "updated_at",
)


class ChatError(QueueError):
    """Static error codes only; neither driver exceptions nor user input escape."""

    def __init__(self, code="operation_failed"):
        self.code = code if isinstance(code, str) and code in _ERRORS else "operation_failed"
        super().__init__(self.code)


def _number(value, low=0, high=2**63 - 2):
    if type(value) is not int or not low <= value <= high:
        raise ChatError("invalid_request")
    return value


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ChatError("invalid_request")
    return value


def _uuid(value):
    if isinstance(value, UUID):
        return value
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise ChatError("invalid_request")
    return UUID(value)


def _key(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or any(not 32 <= ord(c) <= 126 for c in value)
    ):
        raise ChatError("invalid_request")
    return value


def _text(value, chars=2000, byte_limit=8192):
    if not isinstance(value, str) or len(value) > 32768 or "\0" in value:
        raise ChatError("invalid_request")
    value = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n")).strip()
    if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in value):
        raise ChatError("invalid_request")
    try:
        if not 1 <= len(value) <= chars or len(value.encode("utf-8")) > byte_limit:
            raise ChatError("invalid_request")
    except UnicodeError:
        raise ChatError("invalid_request") from None
    return value


def _snapshot(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "generation_id",
        "index_revision",
        "data_revision",
    }:
        raise ChatError("invalid_request")
    return {
        "generation_id": str(_uuid(value["generation_id"])),
        "index_revision": _number(value["index_revision"]),
        "data_revision": _number(value["data_revision"]),
    }


def _result(value, snapshot, revision):
    if not isinstance(value, dict):
        raise ChatError("invalid_request")
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_RESULT_BYTES or "\0" in encoded:
            raise ChatError("invalid_request")
        result = json.loads(encoded)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ChatError("invalid_request") from None
    # Semantic citation/format validation belongs to the service. Bind its result
    # to the exact version checked in this transaction, including null snapshots.
    if (
        result.get("status")
        not in ("answered", "partially_answered", "insufficient_evidence", "conflicting_evidence")
        or not isinstance(result.get("answer"), str)
        or "\0" in result["answer"]
        or result.get("snapshot") != snapshot
        or type(result.get("context_revision")) is not int
        or result["context_revision"] != revision
        or (result["status"] != "insufficient_evidence" and snapshot is None)
    ):
        raise ChatError("invalid_request")
    try:
        validate_evidence_assessment(result)
    except AnswerError:
        raise ChatError("invalid_request") from None
    return result


def _public(row):
    result = {key: row[key] for key in _PUBLIC_RESPONSE}
    for key in ("response_id", "conversation_id"):
        result[key] = str(result[key])
    for key in ("created_at", "updated_at"):
        result[key] = result[key].isoformat()
    return result


def _conversation_public(row):
    return {
        "conversation_id": str(row["conversation_id"]),
        "topic_id": row["topic_id"],
        "title": row["title"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


def _message_public(row):
    return {
        "seq": row["seq"],
        "role": row["role"],
        "text": row["text"],
        "response_id": str(row["response_id"]),
    }


def _memory_public(row):
    return {
        "scope": "topic" if row["scope_key"] else "profile",
        "topic_id": row["scope_key"] or None,
        "key": row["key"],
        "version": row["version"],
        "value": row["value"],
    }


class ChatRepository(QueueRepository):
    def __init__(self, dsn):
        try:
            super().__init__(dsn)
        except (ValueError, QueueError):
            raise ChatError("invalid_request") from None

    @contextmanager
    def _transaction(self):
        # Inherit explicit DSN, driver context cleanup and bounded DB timeouts.
        try:
            with super()._transaction() as conn:
                yield conn
        except ChatError:
            raise
        except QueueError:
            raise ChatError("operation_failed") from None

    def migrate(self):
        with self._transaction() as conn:
            self.migrate_on_connection(conn)

    @staticmethod
    def migration_manifest():
        resources = sorted(
            (
                p
                for p in files("vka_core").joinpath("chat_sql").iterdir()
                if p.name.endswith(".sql")
            ),
            key=lambda p: p.name,
        )
        if not resources:
            raise ChatError("migration_missing")
        return {
            p.name: sha256(p.read_bytes()).hexdigest()
            for p in resources
        }

    @staticmethod
    def migrate_on_connection(conn):
        """Apply packaged chat migrations on an already-owned transaction connection."""
        resources = sorted(
            (
                p
                for p in files("vka_core").joinpath("chat_sql").iterdir()
                if p.name.endswith(".sql")
            ),
            key=lambda p: p.name,
        )
        expected = ChatRepository.migration_manifest()
        if not resources or set(expected) != {p.name for p in resources}:
            raise ChatError("migration_missing")
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(846271930131)")
            # Repository-owned connections use dict rows, while operator-held
            # connections use psycopg's default tuple rows.
            schema_row = conn.execute(
                "SELECT to_regnamespace('vka_chat') AS schema"
            ).fetchone()
            exists = schema_row["schema"] if isinstance(schema_row, Mapping) else schema_row[0]
            if exists is None:
                conn.execute("CREATE SCHEMA vka_chat")
                conn.execute(
                    "CREATE TABLE vka_chat.migrations "
                    "(version text PRIMARY KEY, checksum text NOT NULL)"
                )
            applied = {}
            for row in conn.execute("SELECT version, checksum FROM vka_chat.migrations"):
                version, checksum = (
                    (row["version"], row["checksum"])
                    if isinstance(row, Mapping)
                    else row
                )
                applied[version] = checksum
            if exists is not None and not applied:
                raise ChatError("migration_unrecognized")
            if applied.keys() - expected.keys():
                raise ChatError("migration_unknown")
            for resource in resources:
                statement = resource.read_text(encoding="utf-8")
                checksum = expected[resource.name]
                if resource.name in applied:
                    if applied[resource.name] != checksum:
                        raise ChatError("migration_checksum")
                    continue
                conn.execute(statement)
                conn.execute(
                    "INSERT INTO vka_chat.migrations VALUES (%s,%s)", (resource.name, checksum)
                )
        return expected

    @staticmethod
    def _owner(conn, owner):
        key = int.from_bytes(
            sha256(_canonical(["vka_chat", owner])).digest()[:8], "big", signed=True
        )
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
        conn.execute(
            "INSERT INTO vka_chat.owner_context(owner_id) VALUES (%s) ON CONFLICT DO NOTHING",
            (owner,),
        )
        return conn.execute(
            "SELECT revision FROM vka_chat.owner_context WHERE owner_id=%s FOR UPDATE", (owner,)
        ).fetchone()["revision"]

    @staticmethod
    def _bump(conn, owner):
        conn.execute(
            "UPDATE vka_chat.owner_context SET revision=revision+1 WHERE owner_id=%s", (owner,)
        )

    @staticmethod
    def _scope(conn, owner, topic):
        VectorRepository._lock_scope(conn, owner, topic)
        row = conn.execute(
            "SELECT * FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s FOR UPDATE",
            (owner, topic),
        ).fetchone()
        if row is None:
            raise ChatError("not_found")
        return row

    @staticmethod
    def _conversation(conn, owner, topic, conversation_id):
        row = conn.execute(
            "SELECT * FROM vka_chat.conversations WHERE owner_id=%s "
            "AND topic_id=%s AND conversation_id=%s AND NOT deleted FOR UPDATE",
            (owner, topic, conversation_id),
        ).fetchone()
        if row is None:
            raise ChatError("not_found")
        return row

    @staticmethod
    def _response(conn, owner, topic, response_id):
        row = conn.execute(
            "SELECT r.* FROM vka_chat.responses r "
            "JOIN vka_chat.conversations c "
            "USING(owner_id,topic_id,conversation_id) WHERE r.owner_id=%s "
            "AND r.topic_id=%s AND response_id=%s AND NOT c.deleted FOR UPDATE OF r",
            (owner, topic, response_id),
        ).fetchone()
        if row is None:
            raise ChatError("not_found")
        return row

    @staticmethod
    def _append(conn, owner, topic, conversation_id, response_id, role, text):
        seq = conn.execute(
            "UPDATE vka_chat.conversations SET next_seq=next_seq+1,"
            "updated_at=clock_timestamp() WHERE owner_id=%s AND topic_id=%s "
            "AND conversation_id=%s RETURNING next_seq",
            (owner, topic, conversation_id),
        ).fetchone()["next_seq"]
        conn.execute(
            "INSERT INTO vka_chat.messages "
            "(owner_id,topic_id,conversation_id,seq,role,text,response_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (owner, topic, conversation_id, seq, role, text, response_id),
        )

    def create_conversation(self, owner, topic, conversation_id, title):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id, title = _uuid(conversation_id), _text(title, 200, 800)
        with self._transaction() as conn:
            self._owner(conn, owner)
            self._scope(conn, owner, topic)
            conn.execute(
                "INSERT INTO vka_chat.conversations "
                "(owner_id,topic_id,conversation_id,title) VALUES (%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (owner, topic, conversation_id, title),
            )
            row = self._conversation(conn, owner, topic, conversation_id)
            if row["title"] != title:
                raise ChatError("conversation_conflict")
            return _conversation_public(row)

    def list_conversations(self, owner, topic, after=None):
        owner, topic = map(_identifier, (owner, topic))
        after = None if after is None else _uuid(after)
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM vka_chat.conversations WHERE owner_id=%s "
                "AND topic_id=%s AND NOT deleted "
                "AND (%s::uuid IS NULL OR conversation_id>%s::uuid) "
                "ORDER BY conversation_id LIMIT 51",
                (owner, topic, after, after),
            ).fetchall()
            return {
                "conversations": [_conversation_public(r) for r in rows[:50]],
                "next_after": str(rows[49]["conversation_id"]) if len(rows) > 50 else None,
            }

    def history(self, owner, topic, conversation_id, after=0, limit=50):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id = _uuid(conversation_id)
        _number(after)
        _number(limit, 1, 100)
        with self._transaction() as conn:
            conversation = self._conversation(conn, owner, topic, conversation_id)
            rows = conn.execute(
                "SELECT seq,role,text,response_id FROM vka_chat.messages "
                "WHERE owner_id=%s AND topic_id=%s AND conversation_id=%s "
                "AND seq>%s ORDER BY seq LIMIT %s",
                (owner, topic, conversation_id, after, limit + 1),
            ).fetchall()
            return {
                "conversation": _conversation_public(conversation),
                "messages": [_message_public(r) for r in rows[:limit]],
                "next_after": rows[limit - 1]["seq"] if len(rows) > limit else None,
            }

    def delete_conversation(self, owner, topic, conversation_id):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id = _uuid(conversation_id)
        with self._transaction() as conn:
            self._owner(conn, owner)
            row = conn.execute(
                "UPDATE vka_chat.conversations SET deleted=true,"
                "updated_at=clock_timestamp() WHERE owner_id=%s AND topic_id=%s "
                "AND conversation_id=%s AND NOT deleted RETURNING conversation_id",
                (owner, topic, conversation_id),
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                "UPDATE vka_chat.responses SET state='cancelled',token=NULL,"
                "error_code='conversation_deleted',updated_at=clock_timestamp() "
                "WHERE owner_id=%s AND topic_id=%s AND conversation_id=%s "
                "AND state='running'",
                (owner, topic, conversation_id),
            )
            self._bump(conn, owner)
            return True

    def begin(self, owner, topic, conversation_id, key, question, run_id):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id, run_id = _uuid(conversation_id), _uuid(run_id)
        key, question = _key(key), _text(question)
        request_hash = sha256(_canonical({"question": question})).hexdigest()
        with self._transaction() as conn:
            revision = self._owner(conn, owner)
            self._conversation(conn, owner, topic, conversation_id)
            row = conn.execute(
                "SELECT * FROM vka_chat.responses WHERE owner_id=%s "
                "AND topic_id=%s AND conversation_id=%s AND key=%s",
                (owner, topic, conversation_id, key),
            ).fetchone()
            if row:
                if row["request_hash"] != request_hash:
                    raise ChatError("idempotency_conflict")
                return {"created": False, "response": _public(row)}
            if key.startswith("research-reanswer:"):
                from vka_core.research import ResearchRepository

                parts = key.split(":")
                if len(parts) != 4 or not all(
                    re.fullmatch("[1-9][0-9]{0,17}", n) for n in parts[2:]
                ):
                    raise ChatError("invalid_request")
                original = parts[1]
                if (
                    not getattr(self, "auto_research_enabled", False)
                    or str(_uuid(original)) != original
                    or not ResearchRepository(self._dsn).can_reanswer(
                        conn, owner, topic, conversation_id, original, question, int(parts[3])
                    )
                ):
                    raise ChatError("invalid_request")
            if conn.execute(
                "SELECT 1 FROM vka_chat.responses WHERE owner_id=%s "
                "AND topic_id=%s AND conversation_id=%s AND state='running'",
                (owner, topic, conversation_id),
            ).fetchone():
                raise ChatError("conversation_busy")
            response_id, token = uuid4(), uuid4()
            row = conn.execute(
                "INSERT INTO vka_chat.responses "
                "(response_id,owner_id,topic_id,conversation_id,key,request_hash,"
                "question,run_id,token,state,context_revision) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'running',%s) RETURNING *",
                (
                    response_id,
                    owner,
                    topic,
                    conversation_id,
                    key,
                    request_hash,
                    question,
                    run_id,
                    token,
                    revision,
                ),
            ).fetchone()
            self._append(conn, owner, topic, conversation_id, response_id, "user", question)
            return {"created": True, "response": _public(row), "token": str(token)}

    @staticmethod
    def _matches(scope, snapshot):
        return snapshot is None or (
            str(scope["active_generation_id"]) == snapshot["generation_id"]
            and scope["index_revision"] == snapshot["index_revision"]
            and scope["data_revision"] == snapshot["data_revision"]
        )

    @classmethod
    def _context_matches(cls, scope, snapshot, *, source_free=False):
        # Legacy source-free rounds have no provenance. Retain them only on a
        # never-indexed, unchanged empty scope, not after sources were added/deleted.
        if snapshot is None:
            return (
                source_free
                and scope["active_generation_id"] is None
                and scope["index_revision"] == 0
                and scope["data_revision"] == 0
            )
        return cls._matches(scope, snapshot)

    @staticmethod
    def _terminal(conn, response_id, state, code):
        conn.execute(
            "UPDATE vka_chat.responses SET state=%s,token=NULL,error_code=%s,"
            "updated_at=clock_timestamp() WHERE response_id=%s",
            (state, code, response_id),
        )

    def finish(self, owner, topic, response_id, token, result, snapshot, context_revision):
        owner, topic = map(_identifier, (owner, topic))
        response_id, token = _uuid(response_id), _uuid(token)
        snapshot = _snapshot(snapshot)
        _number(context_revision)
        result = _result(result, snapshot, context_revision)
        with self._transaction() as conn:
            revision = self._owner(conn, owner)
            scope = self._scope(conn, owner, topic)
            row = self._response(conn, owner, topic, response_id)
            try:
                validate_evidence_assessment(result, question=row["question"])
            except AnswerError:
                raise ChatError("invalid_request") from None
            if row["state"] != "running" or row["token"] != token:
                return False
            if not conn.execute(
                "SELECT 1 FROM vka_chat.responses WHERE response_id=%s "
                "AND deadline_at>clock_timestamp()",
                (response_id,),
            ).fetchone():
                self._terminal(conn, response_id, "failed", "process_interrupted")
                return False
            if revision != context_revision or row["context_revision"] != revision:
                self._terminal(conn, response_id, "failed", "context_changed")
                return False
            if not self._matches(scope, snapshot):
                self._terminal(conn, response_id, "failed", "snapshot_changed")
                return False
            if not self._finish_guard(conn, owner, topic, response_id, result):
                self._terminal(conn, response_id, "failed", "authorization_changed")
                return False
            conn.execute(
                "UPDATE vka_chat.responses SET state='succeeded',token=NULL,result=%s,"
                "snapshot=%s,updated_at=clock_timestamp() WHERE response_id=%s",
                (Jsonb(result), Jsonb(snapshot) if snapshot is not None else None, response_id),
            )
            self._append(
                conn,
                owner,
                topic,
                row["conversation_id"],
                response_id,
                "assistant",
                display_answer_text(result),
            )
            self._after_finish(conn, owner, topic, response_id)
            return True

    def _after_finish(self, conn, owner, topic, response_id):
        """Optional local scheduling in this transaction; never external IO."""

    def _finish_guard(self, conn, owner, topic, response_id, result):
        """Called under the owner/scope locks; public chat adds its billing/grant check."""
        return True

    def fail(self, owner, topic, response_id, token, code):
        owner, topic = map(_identifier, (owner, topic))
        response_id, token = _uuid(response_id), _uuid(token)
        # Error codes are labels, never exception text or request content.
        if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code):
            raise ChatError("invalid_request")
        with self._transaction() as conn:
            self._owner(conn, owner)
            row = self._response(conn, owner, topic, response_id)
            if row["state"] != "running" or row["token"] != token:
                return False
            self._terminal(conn, response_id, "failed", code)
            return True

    def cancel(self, owner, topic, response_id):
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        with self._transaction() as conn:
            self._owner(conn, owner)
            row = self._response(conn, owner, topic, response_id)
            if row["state"] == "cancelled":
                return True
            if row["state"] != "running":
                return False
            self._terminal(conn, response_id, "cancelled", "cancelled")
            return True

    def get_response(self, owner, topic, response_id):
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        with self._transaction() as conn:
            return _public(self._response(conn, owner, topic, response_id))

    def get_by_key(self, owner, topic, conversation_id, key):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id, key = _uuid(conversation_id), _key(key)
        with self._transaction() as conn:
            self._conversation(conn, owner, topic, conversation_id)
            row = conn.execute(
                "SELECT * FROM vka_chat.responses WHERE owner_id=%s "
                "AND topic_id=%s AND conversation_id=%s AND key=%s",
                (owner, topic, conversation_id, key),
            ).fetchone()
            return _public(row) if row else None

    def recover_expired(self, owner):
        owner = _identifier(owner)
        with self._transaction() as conn:
            self._owner(conn, owner)
            rows = conn.execute(
                "SELECT response_id FROM vka_chat.responses WHERE owner_id=%s "
                "AND state='running' AND deadline_at<=clock_timestamp() "
                "ORDER BY deadline_at,response_id FOR UPDATE LIMIT 100",
                (owner,),
            ).fetchall()
            for row in rows:
                self._terminal(conn, row["response_id"], "failed", "process_interrupted")
            return len(rows)

    def context(self, owner, topic, conversation_id):
        owner, topic = map(_identifier, (owner, topic))
        conversation_id = _uuid(conversation_id)
        with self._transaction() as conn:
            revision = self._owner(conn, owner)
            scope = self._scope(conn, owner, topic)
            self._conversation(conn, owner, topic, conversation_id)
            rounds = conn.execute(
                "SELECT r.response_id,r.snapshot,r.context_revision FROM vka_chat.responses r "
                "JOIN vka_chat.messages m ON m.response_id=r.response_id "
                "AND m.role='assistant' WHERE r.owner_id=%s AND r.topic_id=%s "
                "AND r.conversation_id=%s AND r.state='succeeded' "
                "ORDER BY m.seq DESC LIMIT %s",
                (owner, topic, conversation_id, RECENT_ROUNDS + OLDER_ROUNDS + 1),
            ).fetchall()
            limited = len(rounds) > RECENT_ROUNDS or any(
                r["context_revision"] != revision for r in rounds
            )
            rounds = [r for r in rounds if r["context_revision"] == revision]
            source_free = False
            if any(r["snapshot"] is None for r in rounds):
                # Lifecycle migration can create revision-zero scopes for legacy
                # sources. Zero revisions alone do not prove there was no source.
                source_free = (
                    conn.execute(
                        "SELECT 1 FROM vka_vector.sources "
                        "WHERE owner_id=%s AND scope_id=%s LIMIT 1",
                        (owner, topic),
                    ).fetchone()
                    is None
                )
            # An obsolete source may have been copied into any older user question.
            # Clear this whole bounded window, retaining the full audit history.
            recent = rounds[:RECENT_ROUNDS]
            ids = [r["response_id"] for r in recent]
            older_ids = []
            if any(
                not self._context_matches(scope, r["snapshot"], source_free=source_free)
                for r in recent
            ):
                ids = []
                limited = True
            else:
                for row in rounds[RECENT_ROUNDS : RECENT_ROUNDS + OLDER_ROUNDS]:
                    if not self._context_matches(scope, row["snapshot"], source_free=source_free):
                        limited = True
                        break
                    older_ids.append(row["response_id"])
            messages = conn.execute(
                "SELECT seq,role,text,response_id FROM vka_chat.messages "
                "WHERE owner_id=%s AND topic_id=%s AND conversation_id=%s "
                "AND response_id=ANY(%s::uuid[]) ORDER BY seq LIMIT 12",
                (owner, topic, conversation_id, ids),
            ).fetchall()
            older = conn.execute(
                "SELECT seq,role,response_id,length(text) AS text_length,"
                "left(text,CASE WHEN role='user' THEN 160 ELSE 240 END) AS text "
                "FROM vka_chat.messages WHERE owner_id=%s AND topic_id=%s "
                "AND conversation_id=%s AND response_id=ANY(%s::uuid[]) ORDER BY seq LIMIT 24",
                (owner, topic, conversation_id, older_ids),
            ).fetchall()
            memories = self._memories(conn, owner, "") + self._memories(conn, owner, topic)
            context = {
                "revision": revision,
                "snapshot": (
                    {
                        "generation_id": str(scope["active_generation_id"]),
                        "index_revision": scope["index_revision"],
                        "data_revision": scope["data_revision"],
                    }
                    if scope["active_generation_id"] is not None
                    else None
                ),
                "messages": [_message_public(r) for r in messages],
                "memories": [_memory_public(r) for r in memories],
                "context_limited": limited,
            }
            entries = excerpts(older)
            if entries:
                summary = {
                    "kind": KIND,
                    "owner_id": owner,
                    "topic_id": topic,
                    "conversation_id": str(conversation_id),
                    "context_revision": revision,
                    "snapshot": context["snapshot"],
                    "entries": entries,
                }
                # Include internal provenance in the same budget, even though
                # only kind/entries are sent to the model. Drop whole oldest pairs.
                while entries and encoded_size(summary) > MAX_SUMMARY_BYTES:
                    entries.pop(0)
                if entries:
                    context["summary"] = summary
            return context

    @staticmethod
    def _head(conn, owner, scope, key):
        return conn.execute(
            "SELECT v.* FROM vka_chat.memory_heads h "
            "JOIN vka_chat.memory_versions v USING(owner_id,scope_key,key,version) "
            "WHERE h.owner_id=%s AND h.scope_key=%s AND h.key=%s",
            (owner, scope, key),
        ).fetchone()

    @staticmethod
    def _memories(conn, owner, scope):
        return conn.execute(
            "SELECT v.* FROM vka_chat.memory_heads h "
            "JOIN vka_chat.memory_versions v USING(owner_id,scope_key,key,version) "
            "WHERE h.owner_id=%s AND h.scope_key=%s AND NOT v.deleted "
            'ORDER BY h.key COLLATE "C" LIMIT 100',
            (owner, scope),
        ).fetchall()

    def _memory_scope(self, conn, owner, topic):
        if topic is not None:
            self._scope(conn, owner, topic)
        return topic or ""

    @staticmethod
    def _write_memory(conn, owner, scope, key, version, value):
        conn.execute(
            "INSERT INTO vka_chat.memory_versions "
            "(owner_id,scope_key,key,version,value,deleted) VALUES (%s,%s,%s,%s,%s,%s)",
            (owner, scope, key, version, value, value is None),
        )
        conn.execute(
            "INSERT INTO vka_chat.memory_heads(owner_id,scope_key,key,version) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT(owner_id,scope_key,key) "
            "DO UPDATE SET version=EXCLUDED.version",
            (owner, scope, key, version),
        )

    def put_memory(self, owner, topic_or_none, key, value, expected_version):
        """CAS head, starting at expected=0. Exact expected+1/value replays are no-ops.

        A changed/newer head conflicts; a tombstone always fences writes, even
        with its current version. Same-value writes using the current version
        intentionally create a new audited version and increment revision.
        """
        owner = _identifier(owner)
        topic = None if topic_or_none is None else _identifier(topic_or_none)
        key, value = _key(key), _text(value)
        _number(expected_version)
        with self._transaction() as conn:
            self._owner(conn, owner)
            scope = self._memory_scope(conn, owner, topic)
            head = self._head(conn, owner, scope, key)
            if head and head["deleted"]:
                raise ChatError("memory_deleted")
            if head and head["version"] == expected_version + 1 and head["value"] == value:
                return _memory_public(head)
            if (head["version"] if head else 0) != expected_version:
                raise ChatError("version_conflict")
            if head is None and len(self._memories(conn, owner, scope)) >= MAX_MEMORIES:
                raise ChatError("memory_limit")
            self._write_memory(conn, owner, scope, key, expected_version + 1, value)
            self._bump(conn, owner)
            return _memory_public(self._head(conn, owner, scope, key))

    def delete_memory(self, owner, topic_or_none, key, expected_version):
        """Append a tombstone; replay preserves the original existence boolean.

        Deleting an absent key at expected=0 returns False but still fences late
        creation. Its version-1 tombstone keeps returning False on replay.
        Deleting a live head returns True, including exact deletion replays.
        """
        owner = _identifier(owner)
        topic = None if topic_or_none is None else _identifier(topic_or_none)
        key = _key(key)
        _number(expected_version)
        with self._transaction() as conn:
            self._owner(conn, owner)
            scope = self._memory_scope(conn, owner, topic)
            head = self._head(conn, owner, scope, key)
            if head and head["deleted"]:
                if expected_version in (head["version"] - 1, head["version"]):
                    return head["version"] > 1
                raise ChatError("version_conflict")
            if (head["version"] if head else 0) != expected_version:
                raise ChatError("version_conflict")
            # Even delete-before-create records a tombstone to fence a late put(0).
            self._write_memory(conn, owner, scope, key, expected_version + 1, None)
            self._bump(conn, owner)
            return head is not None

    def list_memories(self, owner, topic_or_none):
        owner = _identifier(owner)
        topic = None if topic_or_none is None else _identifier(topic_or_none)
        with self._transaction() as conn:
            self._owner(conn, owner)
            scope = self._memory_scope(conn, owner, topic)
            return [_memory_public(r) for r in self._memories(conn, owner, scope)]
