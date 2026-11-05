"""Bounded prompt and evidence contracts; citation validity is not model quality approval."""

import json
import unicodedata
from dataclasses import dataclass


class AnswerError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def question_text(value):
    if not isinstance(value, str):
        raise AnswerError("invalid_request")
    try:
        value = unicodedata.normalize(
            "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
        ).strip()
        if not 1 <= len(value) <= 2000 or len(value.encode("utf-8")) > 8192:
            raise ValueError
        if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in value):
            raise ValueError
    except (ValueError, UnicodeError):
        raise AnswerError("invalid_request") from None
    return value


def retrieval_query(question, messages):
    """Use one already-scoped user turn for a short, explicitly referential query.

    The caller supplies only valid conversation context, not the full audit history.
    This bounded lexical heuristic neither resolves arbitrary references nor promotes
    previous text to evidence; the original question still goes to the model.
    """
    question = question_text(question)
    referential = any(
        word in question
        for word in (
            "它",
            "这个",
            "那个",
            "上述",
            "前者",
            "后者",
            "为什么",
            "还有",
            "这份",
            "那份",
            "这些",
            "那些",
            "这段",
            "那段",
            "这条",
            "那条",
            "这项",
            "那项",
        )
    )
    if len(question) <= 48 and referential:
        previous = next((m["text"] for m in reversed(messages) if m.get("role") == "user"), "")
        if previous and previous != question:
            return (previous[:160] + "\n追问：" + question)[:256]
    return question[:256]


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


@dataclass(frozen=True)
class PromptBundle:
    payload: dict
    evidence: tuple
    context_revision: int


def build_prompt(question, context, evidence):
    question = question_text(question)
    revision = context.get("revision")
    if type(revision) is not int or revision < 0:
        raise AnswerError("invalid_context")
    payload = {
        "question": question,
        "history": [],
        "memories": [],
        "evidence": [],
        "context_limited": False,
    }
    selected = []
    seen = set()
    for item in evidence[:5]:
        text = item.get("text")
        if not isinstance(text, str) or not text or item.get("chunk_id") in seen:
            raise AnswerError("invalid_evidence")
        seen.add(item["chunk_id"])
        row = {k: item[k] for k in ("chunk_id", "source_id", "version_sha256", "start", "end")}
        row["text"] = text[:1200]
        row["end"] = row["start"] + len(row["text"])
        payload["evidence"].append(row)
        if len(_encoded(payload)) > 30000:
            payload["evidence"].pop()
            payload["context_limited"] = True
            break
        selected.append(row)
        if len(text) > 1200:
            payload["context_limited"] = True
    if len(selected) < len(evidence):
        payload["context_limited"] = True
    # Explicit memories outrank conversational history. Never infer/promote profile facts.
    memory_chars = 0
    for item in context.get("memories", []):
        row = {k: item[k] for k in ("scope", "key", "value", "version")}
        memory_chars += len(row["value"])
        payload["memories"].append(row)
        if memory_chars > 2000 or len(payload["memories"]) > 20 or len(_encoded(payload)) > 30000:
            payload["memories"].pop()
            payload["context_limited"] = True
            break
    history = context.get("messages", [])
    history_chars = 0
    for item in reversed(history[-12:]):
        if item.get("role") not in ("user", "assistant") or not isinstance(item.get("text"), str):
            raise AnswerError("invalid_context")
        text = item["text"][:1500]
        history_chars += len(text)
        row = {"role": item["role"], "text": text}
        payload["history"].insert(0, row)
        if history_chars > 4000 or len(_encoded(payload)) > 30000:
            payload["history"].pop(0)
            payload["context_limited"] = True
            break
        if text != item["text"]:
            payload["context_limited"] = True
    payload["context_limited"] |= len(payload["history"]) < len(history)
    return PromptBundle(payload, tuple(selected), revision)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def validate_answer(raw, bundle):
    try:
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > 32768:
            raise ValueError
        result = json.loads(
            raw,
            object_pairs_hook=_unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        if not isinstance(result, dict) or set(result) != {"status", "answer", "citations"}:
            raise ValueError
        if result["status"] not in ("answered", "insufficient_evidence"):
            raise ValueError
        answer = result["answer"]
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 6000:
            raise ValueError
        if any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in answer):
            raise ValueError
        citations = result["citations"]
        if not isinstance(citations, list) or len(citations) > 8:
            raise ValueError
        if (result["status"] == "answered") != bool(citations):
            raise ValueError
        by_id = {r["chunk_id"]: r for r in bundle.evidence}
        normalized = []
        seen = set()
        for row in citations:
            if not isinstance(row, dict) or set(row) != {"chunk_id", "quote"}:
                raise ValueError
            if not isinstance(row["chunk_id"], str) or not isinstance(row["quote"], str):
                raise ValueError
            evidence = by_id.get(row["chunk_id"])
            quote = row["quote"]
            if not evidence or not 2 <= len(quote) <= 1200 or not quote.strip():
                raise ValueError
            offset = evidence["text"].find(quote)
            pair = (row["chunk_id"], quote)
            if offset < 0 or pair in seen:
                raise ValueError
            seen.add(pair)
            normalized.append(
                {
                    **row,
                    "source_id": evidence["source_id"],
                    "version_sha256": evidence["version_sha256"],
                    "start": evidence["start"] + offset,
                    "end": evidence["start"] + offset + len(quote),
                }
            )
        return {"status": result["status"], "answer": answer.strip(), "citations": normalized}
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        raise AnswerError("invalid_model_answer") from None
