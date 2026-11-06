"""DEV039 offline challenge. Uses retained q08 rows and no test-suite imports."""
import asyncio
import json
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

from pydantic import ValidationError
from starlette.requests import Request
from vka_api import chat_models as wire
from vka_api.chat_routes import events
from vka_core.chat_contracts import AnswerError, assess_evidence, build_prompt, validate_answer
from vka_core.chat_store import ChatError, _result
from vka_core.chat_stream import ChatStreamRepository, cursor

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "evals/synthetic-scenarios-v1/main/run-03.json"
CASE = next(c for c in json.loads(INPUT.read_text())["retrieval"]["cases"] if c["id"] == "q08")
ROWS = [next(r for r in CASE["evidence"] if r["source_id"] == "qinglan-opening-" + month)
        for month in ("march", "april")]
QUOTES = ["此公告只规定三月安排；四月安排另行公布。", "四月一日前仍按三月公告执行。"]
RID = UUID("00000000-0000-4000-8000-000000000039")
SNAP = {"generation_id": str(RID), "index_revision": 2, "data_revision": 9}
EXPECTED = ("两份资料的说法可能不一致。请核对日期和适用范围。\n\n"
            "来源 qinglan-opening-march：" + QUOTES[0] +
            "\n\n来源 qinglan-opening-april：" + QUOTES[1])


def classify(rows, quotes):
    prompt = build_prompt(CASE["query"], {"revision": 3}, rows)
    cites = [{"chunk_id": row["chunk_id"], "quote": quote}
             for row, quote in zip(rows, quotes, strict=True)]
    raw = json.dumps({"status": "conflicting_evidence", "answer": "请核对。", "citations": cites})
    result = assess_evidence(validate_answer(raw, prompt), len(prompt.evidence),
                             evidence=prompt.evidence)
    result.update(snapshot=SNAP, context_revision=3, context_limited=False, model_id="fixture",
                  usage={"input_tokens": 42, "output_tokens": 15})
    return result


def canonical():
    result = classify(ROWS, QUOTES)
    assert result["evidence_assessment"] == {"outcome": "possible_conflict", "provided_count": 2}
    assert result["answer"] == EXPECTED
    for cite, row, quote in zip(result["citations"], ROWS, QUOTES, strict=True):
        offset = row["start"] + row["text"].index(quote)
        assert cite == {k: row[k] for k in ("source_id", "chunk_id", "version_sha256")} | {
            "quote": quote, "start": offset, "end": offset + len(quote)}
    assert _result(result, SNAP, 3) == result
    assert wire.Answer.model_validate(result).model_dump() == result
    return result


def reject(call, exception, code=None):
    try:
        call()
    except exception as exc:
        if code is not None:
            assert exc.code == code, (exc.code, code)
        return
    raise AssertionError("unexpected acceptance")


def mock_output_rejected(rows, quotes):
    reject(lambda: classify(rows, quotes), AnswerError, "invalid_model_answer")


def legacy():
    base = canonical()
    del base["evidence_assessment"]
    for status in ("answered", "insufficient_evidence"):
        old = dict(base, status=status, answer="旧轮次",
                   citations=base["citations"][:1] if status == "answered" else [])
        assert _result(old, SNAP, 3) == old
        assert wire.Answer.model_validate(old).evidence_assessment is None


def invalid_save(change):
    result = canonical()
    result.update(change)
    paths = {
        "save": (lambda: _result(result, result["snapshot"], 3), ChatError),
        "api": (lambda: wire.Answer.model_validate(result), ValidationError),
    }
    accepted = []
    for name, (operation, error_type) in paths.items():
        try:
            operation()
            accepted.append(name)
        except error_type as error:
            if isinstance(error, ChatError):
                assert error.code == "invalid_request"
    assert not accepted, f"accepted malformed result at {accepted}"


async def replay():
    result = canonical()
    row = dict(response_id=RID, conversation_id=RID, topic_id="demo", state="succeeded",
               question=CASE["query"], result=result, error_code=None, stream_seq=4, batch_seq=2,
               created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
    # Supply event rows as a DB double. Production guards, pagination and SSE encoder run.
    cut = EXPECTED.index("\n\n来源 qinglan-opening-april")
    records = [
        dict(stream_seq=2, kind="text", batch_seq=1, text=EXPECTED[:cut], state=None),
        dict(stream_seq=3, kind="text", batch_seq=2, text=EXPECTED[cut:], state=None),
        dict(stream_seq=4, kind="terminal", batch_seq=None, text=None, state="succeeded"),
    ]
    conn = Mock()
    def select(sql, params):
        assert "FROM vka_chat.response_events" in sql
        response, after, limit = params
        assert response == RID and limit == 1
        return Mock(fetchall=lambda: [e for e in records if e["stream_seq"] > after][:limit])

    conn.execute.side_effect = select
    scope = dict(active_generation_id=RID, index_revision=2, data_revision=9)
    streams = ChatStreamRepository.__new__(ChatStreamRepository)
    streams._transaction = lambda: nullcontext(conn)
    streams._owner = lambda *_: 3
    streams._scope = lambda *_: scope
    streams._response = lambda *_: row
    streams.result_guard = lambda *_: True
    snap = wire.Snapshot.model_validate(streams.snapshot("owner", "demo", str(RID)))
    assert snap.text == EXPECTED and snap.response.result.answer == snap.text

    async def receive():
        return {"type": "http.request", "body": b""}

    async def stream():
        app = SimpleNamespace(state=SimpleNamespace(chat_streams=streams,
                              settings=SimpleNamespace(api_owner_id="owner")))
        req = Request({"type": "http", "app": app, "headers": [],
                       "query_string": ("after=" + cursor(RID, 1)).encode()}, receive)
        return await events(req, "demo", str(RID))

    def read(frame):
        event_id, data = frame.rstrip().split("\n")
        payload = json.loads(data.removeprefix("data: "))
        assert event_id == "id: " + cursor(RID, payload["stream_seq"])
        return payload

    response = await stream()
    decoded = [read(frame) async for frame in response.body_iterator]
    assert [event["stream_seq"] for event in decoded] == [2, 3, 4]
    assert decoded[-1]["state"] == "succeeded"
    assert "".join(event["text"] or "" for event in decoded) == snap.text
    response = await stream()
    assert read(await anext(response.body_iterator))["text"] == EXPECTED[:cut]
    scope["data_revision"] += 1
    assert [frame async for frame in response.body_iterator] == [": resnapshot required\n\n"]
    stale = await stream()
    assert stale.status_code == 409 and json.loads(stale.body)["error"]["code"] == "snapshot_changed"


def same_source():
    rows = deepcopy(ROWS)
    rows[1]["source_id"] = rows[0]["source_id"]
    mock_output_rejected(rows, QUOTES)


def same_quote():
    # Adversarial variants of an existing source phrase, one with combining accent and space.
    variants = ["四月 café", "四月\u3000cafe\u0301"]
    rows = [dict(row, text=quote, end=len(quote)) for row, quote in zip(ROWS, variants)]
    mock_output_rejected(rows, variants)


if __name__ == "__main__":
    probes = {
        "different_months_only_possible": canonical,
        "same_source_different_chunks": same_source,
        "nfc_whitespace_twins": same_quote,
        "old_states_without_assessment": legacy,
        "conflict_missing_assessment": lambda: invalid_save({"evidence_assessment": None}),
        "conflict_missing_snapshot": lambda: invalid_save({"snapshot": None}),
        "conflict_missing_model": lambda: invalid_save({"model_id": None}),
        "conflict_missing_usage": lambda: invalid_save({"usage": None}),
        "snapshot_resume_then_revision_change": lambda: asyncio.run(replay()),
    }
    failures = {}
    for name, probe in probes.items():
        try:
            probe()
            print(name, "PASS")
        except Exception as error:
            import traceback
            failures[name] = type(error).__name__
            print(name, "FAIL", traceback.format_exc())
    raise SystemExit(bool(failures))
