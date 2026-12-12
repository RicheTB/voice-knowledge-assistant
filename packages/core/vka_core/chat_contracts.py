"""Bounded prompt and evidence contracts; citation validity is not model quality approval."""

import json
import re
import unicodedata
from dataclasses import dataclass

from vka_core.conversation_digest import KIND, validate_summary
from vka_core.location_grounding import location_claims_supported
from vka_core.schedule_grounding import schedule_object_supported


class AnswerError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


INSUFFICIENT_ANSWERS = {
    "no_candidates": (
        "本次检索没有返回可用资料片段。请补充资料，或明确问题中的对象和时间范围后重试。"
    ),
    "location_unverified": (
        "回答中的位置陈述没有得到所引原文的逐句支持。请核对资料中的地点、时间或限定条件后再问。"
    ),
    "time_unverified": (
        "所引原文未能在同一地点的语句中支持回答中的全部时刻。"
        "请核对地点与原文时间后再问。"
    ),
    "model_abstained": (
        "已检索到资料片段，但模型未能据此给出有证据支持的回答。"
        "请补充相关资料，或缩小问题范围后重试。"
    ),
}


CONFLICT_NOTICE = "两份资料的说法可能不一致。请核对日期和适用范围。"
PARTIAL_NOTICE = "本次未能回答："
PARTIAL_ANSWER_MAX_LENGTH = 4000


def _valid_answer_text(value, max_length):
    return (
        isinstance(value, str)
        and len(value) <= max_length
        and bool(value.strip())
        and not any(
            unicodedata.category(char).startswith("C") and char not in "\n\t" for char in value
        )
    )


def _valid_unanswered_questions(value):
    return (
        type(value) is list
        and 1 <= len(value) <= 5
        and all(
            isinstance(item, str)
            and 2 <= len(item) <= 160
            and item == item.strip()
            and item == unicodedata.normalize("NFC", item)
            and not any(unicodedata.category(c).startswith("C") for c in item)
            for item in value
        )
        and len(set(value)) == len(value)
    )


def display_answer_text(result):
    """Return the complete user-facing text, including canonical partial-answer gaps."""
    answer = result["answer"]
    if result.get("status") != "partially_answered":
        return answer
    unanswered = result.get("unanswered_questions")
    if not _valid_unanswered_questions(unanswered):
        raise AnswerError("invalid_model_answer")
    return answer + "\n\n" + PARTIAL_NOTICE + "\n" + "\n".join(
        f"- {question}" for question in unanswered
    )


def conflict_answer(citations):
    """Build the deliverable text solely from the two validated source excerpts."""
    if not isinstance(citations, list) or len(citations) != 2:
        raise AnswerError("invalid_model_answer")
    sources, chunks, excerpts = set(), set(), set()
    lines = [CONFLICT_NOTICE]
    for item in citations:
        if not isinstance(item, dict) or set(item) != {
            "source_id",
            "chunk_id",
            "version_sha256",
            "quote",
            "start",
            "end",
        }:
            raise AnswerError("invalid_model_answer")
        source, chunk, version = item["source_id"], item["chunk_id"], item["version_sha256"]
        quote, start, end = item["quote"], item["start"], item["end"]
        if (
            not isinstance(source, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", source) is None
            or not isinstance(chunk, str)
            or re.fullmatch(r"[a-f0-9]{64}", chunk) is None
            or not isinstance(version, str)
            or re.fullmatch(r"[a-f0-9]{64}", version) is None
            or not isinstance(quote, str)
            or not 2 <= len(quote) <= 1200
            or not quote.strip()
            or any(unicodedata.category(c) in {"Cs", "Cf", "Cc"} and c not in "\t\n" for c in quote)
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= 250000
            or end - start != len(quote)
        ):
            raise AnswerError("invalid_model_answer")
        sources.add(source)
        chunks.add(chunk)
        excerpts.add("".join(unicodedata.normalize("NFC", quote).split()))
        lines.append(f"来源 {source}：{quote}")
    if len(sources) != 2 or len(chunks) != 2 or len(excerpts) != 2:
        raise AnswerError("invalid_model_answer")
    return "\n\n".join(lines)


# Recognize direct clock questions and short schedule queries. Bare mentions of
# time (duration, complexity, etc.) do not by themselves request a clock time.
_CLOCK_QUESTION = re.compile(
    r"(?<!任)何时|什么时候|什么时间(?!段|内|范围|复杂度)|"
    r"(?<![这那哪])几点(?!建议|意见|原因|理由|要求|说明|注意|看法|区别)"
)
_WHICH_CLOCK_QUESTION = re.compile(
    r"哪几点.{0,8}(?:发车|发船|离港|出发|起飞|到达|到站|抵达|开门|关门|营业|开放|"
    r"开始|结束|截止|停运|停业|集合|检票|入场|闭馆|开馆|下班|上班|报到|上映|"
    r"启用|到期|送达|降落|发售|发放|收车|上课|开课|下课)"
)
_SCHEDULE_QUESTION = re.compile(
    r"(?:^(?:请问)?(?:时间|时刻)|"
    r"(?:开放|开门|关门|营业|开始|结束|截止|发车|发船|到站|出发|到达|预约|报名|"
    r"检票|入场|闭馆|开馆)(?:的)?(?:时间|时刻))"
    r"(?:是(?:多少|什么)|为多少)?[呢啊]?$"
)
_TIME_CHANGE_QUESTION = re.compile(
    r"(?:怎么|如何)(?:修改|更改|延长|缩短|调整|变更|设定|设置)|"
    r"(?:能否|可否|能不能|可不可以|是否能|是否可以|是否可)(?:直接)?"
    r"(?:延长|缩短|修改|更改|调整|变更|提前|推迟|设定|设置)(?!后)"
    r"(?:(?!后)[^，。！？?]{1,8}的)?"
    r"(?:开放|营业|发车|发船|闭馆|报名|入场|工作)?(?:时间|时刻)|"
    r"(?:能否|可否|可以|能不能|可不可以|是否能|是否可以|是否可).{0,6}(?:把|将).{0,10}"
    r"(?:时间|时刻|开放|营业|发车|发船|闭馆|报名|入场|工作).{0,6}"
    r"(?:延长|缩短|修改|更改|调整|变更|提前|推迟|设定|设置)"
)
_CLOCK = re.compile(
    r"(?<![A-Za-z0-9_])(?<!\d:)(?:[01][0-9]|2[0-3]):[0-5][0-9](?![A-Za-z0-9_]|:\d)"
)


def _clock_times_supported(question, answer, evidence, citations):
    answer_times = _CLOCK.findall(answer)
    claimed = set(answer_times)
    if not claimed:
        return True
    if not _CLOCK_QUESTION.search(question):
        clauses = [part.strip() for part in re.split(r"[？?。！!，,；;\n]", question)]
        if not any(_WHICH_CLOCK_QUESTION.search(c) for c in clauses) and not any(
            _SCHEDULE_QUESTION.search(c) and not _TIME_CHANGE_QUESTION.search(c) for c in clauses
        ):
            return True

    # Match whole tokens in the original supplied chunk, then require containment
    # in one validated span. Slicing the quote first could turn 110:00 into 10:00.
    rows = {row["chunk_id"]: row for row in evidence}
    for citation in citations:
        row = rows[citation["chunk_id"]]
        start, end = citation["start"] - row["start"], citation["end"] - row["start"]
        for match in _CLOCK.finditer(row["text"]):
            if start <= match.start() and match.end() <= end:
                claimed.discard(match.group())
    return not claimed and schedule_object_supported(
        question, answer, citations, set(answer_times)
    )


def assess_evidence(result, provided_count, *, evidence=(), question=""):
    """Describe the executed path, never semantic confidence or model accuracy.

    Called only after validating the model's original response. Refusal text is
    canonicalized before persistence so history and stream batches agree.
    """
    if type(provided_count) is not int or not 0 <= provided_count <= 5:
        raise AnswerError("invalid_evidence")
    if result["status"] in ("answered", "partially_answered"):
        if not location_claims_supported(result["answer"], evidence, result["citations"]):
            outcome = "location_unverified"
        elif not _clock_times_supported(question, result["answer"], evidence, result["citations"]):
            outcome = "time_unverified"
        else:
            outcome = "citations_validated"
        if outcome in INSUFFICIENT_ANSWERS:
            result = {**result, "status": "insufficient_evidence", "citations": []}
            result.pop("unanswered_questions", None)
    elif result["status"] == "conflicting_evidence":
        outcome = "possible_conflict"
    else:
        outcome = "model_abstained" if provided_count else "no_candidates"
    result = {
        **result,
        "evidence_assessment": {
            "outcome": outcome,
            "provided_count": provided_count,
        },
    }
    if outcome in INSUFFICIENT_ANSWERS:
        result["answer"] = INSUFFICIENT_ANSWERS[outcome]
    return result


def _valid_conflict_metadata(result):
    snapshot, usage = result.get("snapshot"), result.get("usage")
    return (
        isinstance(result.get("model_id"), str)
        and bool(result["model_id"].strip())
        and isinstance(usage, dict)
        and set(usage) == {"input_tokens", "output_tokens"}
        and all(type(v) is int and 0 <= v <= 1_000_000 for v in usage.values())
        and isinstance(snapshot, dict)
        and set(snapshot) == {"generation_id", "index_revision", "data_revision"}
        and isinstance(snapshot["generation_id"], str)
        and re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", snapshot["generation_id"]
        )
        is not None
        and all(
            type(snapshot[k]) is int and 0 <= snapshot[k] <= 2**63 - 1
            for k in ("index_revision", "data_revision")
        )
    )


def _valid_answer_snapshot(snapshot):
    return (
        isinstance(snapshot, dict)
        and set(snapshot) == {"generation_id", "index_revision", "data_revision"}
        and isinstance(snapshot["generation_id"], str)
        and re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
            snapshot["generation_id"],
        )
        is not None
        and all(
            type(snapshot[key]) is int and 0 <= snapshot[key] <= 2**63 - 1
            for key in ("index_revision", "data_revision")
        )
    )


def _valid_partial_citations(citations):
    if not isinstance(citations, list) or not 1 <= len(citations) <= 8:
        return False
    required = {
        "chunk_id",
        "source_id",
        "version_sha256",
        "quote",
        "start",
        "end",
    }
    for citation in citations:
        if not isinstance(citation, dict) or set(citation) != required:
            return False
        quote, start, end = citation["quote"], citation["start"], citation["end"]
        if (
            not isinstance(citation["chunk_id"], str)
            or re.fullmatch(r"[a-f0-9]{64}", citation["chunk_id"]) is None
            or not isinstance(citation["source_id"], str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", citation["source_id"])
            is None
            or not isinstance(citation["version_sha256"], str)
            or re.fullmatch(r"[a-f0-9]{64}", citation["version_sha256"]) is None
            or not isinstance(quote, str)
            or not 2 <= len(quote) <= 1200
            or not quote.strip()
            or quote != unicodedata.normalize("NFC", quote)
            or any(
                unicodedata.category(char) in {"Cs", "Cf", "Cc"} and char not in "\t\n"
                for char in quote
            )
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= 250000
            or end - start != len(quote)
        ):
            return False
    return True


def validate_evidence_assessment(result, *, question=None):
    """Validate optional saved metadata without inventing a classification for legacy data."""
    assessment = result.get("evidence_assessment")
    status = result.get("status")
    unanswered = result.get("unanswered_questions")
    if status == "partially_answered":
        if (
            not _valid_answer_text(result.get("answer"), PARTIAL_ANSWER_MAX_LENGTH)
            or not _valid_unanswered_questions(unanswered)
            or not _valid_partial_citations(result.get("citations"))
            or not _valid_answer_snapshot(result.get("snapshot"))
            or (
                question is not None
                and (
                    not isinstance(question, str)
                    or any(item not in question for item in unanswered)
                )
            )
        ):
            raise AnswerError("invalid_model_answer")
    elif unanswered not in (None, []):
        raise AnswerError("invalid_model_answer")
    if assessment is None:
        if status in ("conflicting_evidence", "partially_answered"):
            raise AnswerError("invalid_model_answer")
        return
    if not isinstance(assessment, dict) or set(assessment) != {"outcome", "provided_count"}:
        raise AnswerError("invalid_model_answer")
    count, outcome = assessment["provided_count"], assessment["outcome"]
    if type(count) is not int or not 0 <= count <= 5 or not isinstance(outcome, str):
        raise AnswerError("invalid_model_answer")
    citations = result.get("citations")
    if not isinstance(citations, list):
        raise AnswerError("invalid_model_answer")
    if outcome == "citations_validated":
        if status not in ("answered", "partially_answered") or count == 0 or not citations:
            raise AnswerError("invalid_model_answer")
        ids = [c.get("chunk_id") for c in citations if isinstance(c, dict)]
        if len(ids) != len(citations) or any(not isinstance(i, str) for i in ids):
            raise AnswerError("invalid_model_answer")
        if len(set(ids)) > count:
            raise AnswerError("invalid_model_answer")
    elif outcome == "possible_conflict":
        if (
            result.get("status") != "conflicting_evidence"
            or count < 2
            or not _valid_conflict_metadata(result)
            or result.get("answer") != conflict_answer(citations)
        ):
            raise AnswerError("invalid_model_answer")
    elif outcome in INSUFFICIENT_ANSWERS:
        if result.get("status") != "insufficient_evidence" or citations:
            raise AnswerError("invalid_model_answer")
        if result.get("answer") != INSUFFICIENT_ANSWERS[outcome]:
            raise AnswerError("invalid_model_answer")
        if (outcome == "no_candidates") != (count == 0):
            raise AnswerError("invalid_model_answer")
        if outcome == "no_candidates" and (
            result.get("model_id") is not None
            or result.get("usage") != {"input_tokens": 0, "output_tokens": 0}
            or any(type(v) is not int for v in result["usage"].values())
        ):
            raise AnswerError("invalid_model_answer")
    else:
        raise AnswerError("invalid_model_answer")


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
    if len(question) <= 48 and not referential:
        # Plural subjects can refer to the preceding turn. Avoid matching a new
        # explicit subject followed by an object pronoun in the middle of a sentence.
        referential = re.match(
            r"^(?:那(?:么)?[，,\s]*)?(?:(?:现在|目前|最近|平时|一般)[，,\s]*)?[他她]们",
            question,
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
        "context_limited": bool(context.get("context_limited", False)),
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
    summary = context.get("summary")
    if summary is not None:
        try:
            if (
                type(summary) is not dict
                or set(summary)
                != {
                    "kind",
                    "owner_id",
                    "topic_id",
                    "conversation_id",
                    "context_revision",
                    "snapshot",
                    "entries",
                }
                or type(summary["context_revision"]) is not int
                or summary.get("context_revision") != revision
                or summary.get("snapshot") != context.get("snapshot")
            ):
                raise ValueError
            wire = validate_summary({"kind": summary["kind"], "entries": summary["entries"]})
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise AnswerError("invalid_context") from None
        payload["context_limited"] = True
        payload["conversation_summary"] = {"kind": KIND, "entries": []}
        for entry in reversed(wire["entries"]):
            payload["conversation_summary"]["entries"].insert(0, entry)
            if len(_encoded(payload)) > 30000:
                payload["conversation_summary"]["entries"].pop(0)
                break
        if not payload["conversation_summary"]["entries"]:
            del payload["conversation_summary"]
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
        if not isinstance(result, dict):
            raise ValueError
        status = result.get("status")
        expected = {"status", "answer", "citations"}
        if status == "partially_answered":
            expected.add("unanswered_questions")
        if set(result) != expected or status not in (
            "answered",
            "partially_answered",
            "insufficient_evidence",
            "conflicting_evidence",
        ):
            raise ValueError
        unanswered = None
        if status == "partially_answered":
            unanswered = result["unanswered_questions"]
            if not _valid_unanswered_questions(unanswered) or any(
                item not in bundle.payload["question"] for item in unanswered
            ):
                raise ValueError
        answer = result["answer"]
        max_answer_length = PARTIAL_ANSWER_MAX_LENGTH if status == "partially_answered" else 6000
        if not _valid_answer_text(answer, max_answer_length):
            raise ValueError
        citations = result["citations"]
        if not isinstance(citations, list) or len(citations) > 8:
            raise ValueError
        if (status != "insufficient_evidence") != bool(citations):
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
        answer = conflict_answer(normalized) if status == "conflicting_evidence" else answer.strip()
        validated = {"status": status, "answer": answer, "citations": normalized}
        if unanswered is not None:
            validated["unanswered_questions"] = unanswered
        return validated
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        raise AnswerError("invalid_model_answer") from None
