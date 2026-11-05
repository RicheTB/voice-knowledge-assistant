"""Rebuildable excerpts, not inferred facts or a model-generated semantic summary.

The repository selects current, scoped rounds under its locks. Only literal
prefixes are copied here. Nothing is persisted, promoted to profile, or fetched.
"""

import json
from uuid import UUID

RECENT_ROUNDS = 6
OLDER_ROUNDS = 12
MAX_TEXT_CHARS = 2400
MAX_SUMMARY_BYTES = 6000
KIND = "extractive-v1"


def encoded_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def excerpts(messages):
    """Take complete pairs, newest first for selection, chronological for delivery."""
    pairs = {}
    for message in messages:
        pairs.setdefault(str(message["response_id"]), {})[message["role"]] = message
    rows = []
    for response_id, pair in pairs.items():
        if set(pair) != {"user", "assistant"}:
            continue
        user, assistant = pair["user"], pair["assistant"]
        question, answer = user["text"][:160], assistant["text"][:240]
        rows.append(
            {
                "response_id": response_id,
                "user_seq": user["seq"],
                "assistant_seq": assistant["seq"],
                "question": question,
                "answer": answer,
                "truncated": len(question) < user.get("text_length", len(user["text"]))
                or len(answer) < assistant.get("text_length", len(assistant["text"])),
            }
        )
    selected = []
    chars = 0
    for row in sorted(rows, key=lambda r: r["assistant_seq"], reverse=True)[:OLDER_ROUNDS]:
        candidate = {"kind": KIND, "entries": [row, *selected]}
        chars += len(row["question"]) + len(row["answer"])
        if chars > MAX_TEXT_CHARS or encoded_size(candidate) > MAX_SUMMARY_BYTES:
            break
        selected.insert(0, row)
    return selected


def validate_summary(value):
    """Strict wire shape; provenance is audit information, never a citation grant."""
    if type(value) is not dict or set(value) != {"kind", "entries"} or value["kind"] != KIND:
        raise ValueError("invalid_summary")
    entries = value["entries"]
    if type(entries) is not list or not 1 <= len(entries) <= OLDER_ROUNDS:
        raise ValueError("invalid_summary")
    previous, chars, ids = 0, 0, set()
    for row in entries:
        if type(row) is not dict or set(row) != {
            "response_id",
            "user_seq",
            "assistant_seq",
            "question",
            "answer",
            "truncated",
        }:
            raise ValueError("invalid_summary")
        if (
            type(row["response_id"]) is not str
            or str(UUID(row["response_id"])) != row["response_id"]
        ):
            raise ValueError("invalid_summary")
        if row["response_id"] in ids:
            raise ValueError("invalid_summary")
        ids.add(row["response_id"])
        if (
            type(row["user_seq"]) is not int
            or type(row["assistant_seq"]) is not int
            or not previous < row["user_seq"] < row["assistant_seq"] < 2**63
            or type(row["truncated"]) is not bool
        ):
            raise ValueError("invalid_summary")
        previous = row["assistant_seq"]
        for key, limit in (("question", 160), ("answer", 240)):
            if type(row[key]) is not str or not 1 <= len(row[key]) <= limit:
                raise ValueError("invalid_summary")
            chars += len(row[key])
    if chars > MAX_TEXT_CHARS or encoded_size(value) > MAX_SUMMARY_BYTES:
        raise ValueError("invalid_summary")
    return value
