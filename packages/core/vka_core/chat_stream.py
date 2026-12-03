"""Coherent snapshots and bounded durable event replay; no in-memory source of truth."""

import re

from vka_core.chat_contracts import AnswerError, display_answer_text, validate_evidence_assessment
from vka_core.chat_store import ChatError, ChatRepository, _identifier, _number, _public, _uuid
from vka_core.queue import QueueError


class StreamError(ChatError):
    def __init__(self, code):
        allowed = {
            "context_changed",
            "snapshot_changed",
            "invalid_cursor",
            "operation_failed",
            "authorization_changed",
        }
        self.code = code if code in allowed else "operation_failed"
        QueueError.__init__(self, self.code)


def cursor(response_id, seq):
    return f"{response_id}:1:{seq}"


def parse_cursor(response_id, value):
    prefix = str(_uuid(response_id)) + ":1:"
    if (
        not isinstance(value, str)
        or not value.startswith(prefix)
        or not re.fullmatch(r"0|[1-9][0-9]{0,2}", value[len(prefix) :])
    ):
        raise StreamError("invalid_cursor")
    seq = int(value[len(prefix) :])
    if seq > 512:
        raise StreamError("invalid_cursor")
    return seq


class ChatStreamRepository(ChatRepository):
    def __init__(self, dsn, *, result_guard=None):
        super().__init__(dsn)
        self.result_guard = result_guard

    def _current(self, conn, owner, topic, response_id):
        revision = self._owner(conn, owner)
        scope = self._scope(conn, owner, topic)
        row = self._response(conn, owner, topic, response_id)
        if row["state"] == "succeeded":
            try:
                validate_evidence_assessment(row["result"], question=row["question"])
                if (
                    row["result"].get("status") == "partially_answered"
                    and (
                        row["snapshot"] is None
                        or row["snapshot"] != row["result"].get("snapshot")
                    )
                ):
                    raise AnswerError("invalid_model_answer")
            except AnswerError:
                raise StreamError("operation_failed") from None
            if row["result"]["context_revision"] != revision:
                raise StreamError("context_changed")
            if not self._matches(scope, row["result"]["snapshot"]):
                raise StreamError("snapshot_changed")
            if self.result_guard is not None and not self.result_guard(
                conn, owner, topic, response_id, row["result"]
            ):
                raise StreamError("authorization_changed")
        return row

    def snapshot(self, owner, topic, response_id):
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        with self._transaction() as conn:
            row = self._current(conn, owner, topic, response_id)
            return {
                "response": _public(row),
                "text": display_answer_text(row["result"]) if row["state"] == "succeeded" else "",
                "batch_seq": row["batch_seq"],
                "cursor": cursor(response_id, row["stream_seq"]),
            }

    def events(self, owner, topic, response_id, after, limit=64):
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        seq = parse_cursor(response_id, after)
        _number(limit, 1, 128)
        with self._transaction() as conn:
            row = self._current(conn, owner, topic, response_id)
            if seq > row["stream_seq"]:
                raise StreamError("invalid_cursor")
            rows = conn.execute(
                "SELECT stream_seq,kind,batch_seq,text,state FROM vka_chat.response_events "
                "WHERE response_id=%s AND stream_seq>%s ORDER BY stream_seq LIMIT %s",
                (response_id, seq, limit),
            ).fetchall()
            # An unexpected hole is an explicit resync, never a silent skipped delta.
            if [r["stream_seq"] for r in rows] != list(range(seq + 1, seq + 1 + len(rows))):
                raise StreamError("invalid_cursor")
            if not rows and seq < row["stream_seq"]:
                raise StreamError("invalid_cursor")
            end = rows[-1]["stream_seq"] if rows else seq
            return {
                "events": [{"stream_id": str(response_id), "generation": 1, **r} for r in rows],
                "cursor": cursor(response_id, end),
                "done": row["state"] != "running" and end == row["stream_seq"],
            }
