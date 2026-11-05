"""Independent DEV018 boundary probes: private PG, synthetic vectors, MockTransport."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import psycopg
from psycopg.types.json import Jsonb
import pytest
from pydantic import ValidationError
from test_chat_http_pg import BASE, ask, grant
from test_chat_http_pg import api as api
from test_grounded_chat import EVIDENCE, Repository, Runtime, Search, model_answer, run
from vka_api.chat_models import Answer
from vka_core.chat_contracts import INSUFFICIENT_ANSWERS
from vka_core.grounded_chat import GroundedChatService

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("reviewer_pg_fixtures", ROOT / "tests/integration/conftest.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
pg_dsn = module.pg_dsn


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    for key in os.environ:
        if key.upper().startswith("VKA_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)


def surfaces(api, rid):
    _, client, cid, *_ = api
    return [client.get(path) for path in (
        f"{BASE}/responses/{rid}",
        f"{BASE}/conversations/{cid}/responses/by-key?key=question-1",
        f"{BASE}/responses/{rid}/snapshot",
        f"{BASE}/responses/{rid}/events?after={rid}:1:0",
    )] + [ask(api), client.post(f"{BASE}/responses/{rid}/cancel", json={})]


@pytest.mark.parametrize("bad", [
    {}, [], "no_candidates", False,
    {"outcome": [], "provided_count": 1},
    {"outcome": "trusted", "provided_count": 1},
    {"outcome": "citations_validated", "provided_count": True},
    {"outcome": "citations_validated", "provided_count": 1.5},
    {"outcome": "citations_validated", "provided_count": "1"},
    {"outcome": "citations_validated", "provided_count": -1},
    {"outcome": "citations_validated", "provided_count": 6},
    {"outcome": "citations_validated", "provided_count": 0},
    {"outcome": "model_abstained", "provided_count": 1},
    {"outcome": "citations_validated", "provided_count": 1, "confidence": 1},
])
def test_reviewer_malformed_metadata_every_current_delivery(api, bad):
    grant(api)
    response = ask(api).json()["response"]
    rid = response["response_id"]
    with psycopg.connect(api[5]) as conn:
        conn.execute("UPDATE vka_chat.responses SET result=jsonb_set(result, '{evidence_assessment}', %s) WHERE response_id=%s", (Jsonb(bad), rid))
    statuses = [r.status_code for r in surfaces(api, rid)]
    print("metadata", repr(bad), "GET/by-key/snapshot/SSE/POST/cancel", statuses)
    assert statuses == [503] * 6
    assert len(api[3]) == 1
    assert api[1].get(BASE + "/model-policy").json()["spent"] == 78
    # Full history is explicitly an audit surface, not revalidated current evidence.
    history = api[1].get(f"{BASE}/conversations/{api[2]}/history")
    assert history.status_code == 200


@pytest.mark.parametrize("legacy", ["absent", "null"])
def test_reviewer_legacy_all_surfaces_preserve_stored_json(api, legacy):
    grant(api)
    api[4]["mode"] = "abstained"
    response = ask(api).json()["response"]
    rid = response["response_id"]
    with psycopg.connect(api[5]) as conn:
        if legacy == "absent":
            conn.execute("UPDATE vka_chat.responses SET result=result-'evidence_assessment' WHERE response_id=%s", (rid,))
        else:
            conn.execute("UPDATE vka_chat.responses SET result=jsonb_set(result, '{evidence_assessment}', 'null') WHERE response_id=%s", (rid,))
        before = conn.execute("SELECT result FROM vka_chat.responses WHERE response_id=%s", (rid,)).fetchone()[0]
    for reply in surfaces(api, rid):
        assert reply.status_code == 200, reply.text
        if "text/event-stream" not in reply.headers.get("content-type", ""):
            assert reply.json()["response"]["result"]["evidence_assessment"] is None
    with psycopg.connect(api[5]) as conn:
        assert conn.execute("SELECT result FROM vka_chat.responses WHERE response_id=%s", (rid,)).fetchone()[0] == before
    assert len(api[3]) == 1


def test_reviewer_refusal_history_is_canonical_in_next_model_prompt(api):
    grant(api)
    api[4]["mode"] = "abstained"
    assert ask(api).json()["response"]["state"] == "succeeded"
    second = ask(api, "question-2")
    assert second.json()["response"]["state"] == "succeeded"
    history = api[3][1]["history"]
    assert history[-1] == {"role": "assistant", "text": INSUFFICIENT_ANSWERS["model_abstained"]}
    assert "火星" not in json.dumps(history, ensure_ascii=False)
    assert api[1].get(BASE + "/model-policy").json()["spent"] == 156


def test_reviewer_inflight_refusal_revoke_charged_but_no_saved_answer(api):
    grant(api)
    app, client, cid, calls, behavior, _ = api
    behavior["mode"] = "abstained"
    behavior["action"] = lambda: app.state.chat_repository.revoke("owner", "topic", 1)
    response = ask(api).json()["response"]
    assert response["state"] == "failed" and response["result"] is None
    assert len(calls) == 1
    assert client.get(BASE + "/model-policy").json()["spent"] == 78
    assert len(client.get(f"{BASE}/conversations/{cid}/history").json()["messages"]) == 1


def test_reviewer_count_is_prompt_count_not_retrieved_or_cited_count():
    class ScopedSearch(Search):
        def resolve(self, owner, topic, snapshot, ids):
            return {"evidence": [row for row in self.evidence if row["chunk_id"] in ids], "missing_chunk_ids": []}
    repo, search, runtime = Repository(), ScopedSearch(), Runtime()
    search.evidence = [{**EVIDENCE, "chunk_id": EVIDENCE["chunk_id"] if i == 0 else str(i) * 64} for i in range(7)]
    response = run(GroundedChatService(repo, search, runtime))
    assert response["state"] == "succeeded", response
    assert response["result"]["evidence_assessment"] == {"outcome": "citations_validated", "provided_count": 5}
    assert len(runtime.calls[0]["evidence"]) == 5
    assert len(response["result"]["citations"]) == 1


@pytest.mark.parametrize("bad", ["metadata", "usage", "citation"])
def test_reviewer_invalid_raw_refusal_never_canonicalized_into_success(bad):
    class InvalidRuntime(Runtime):
        async def generate(self, payload):
            output = await super().generate(payload)
            raw = {"status": "insufficient_evidence", "answer": "RAW_REFUSAL_SENTINEL", "citations": []}
            if bad == "metadata":
                raw["evidence_assessment"] = {"outcome": "no_candidates", "provided_count": 0}
            elif bad == "usage":
                output["input_tokens"] = True
            else:
                raw["citations"] = [{"chunk_id": EVIDENCE["chunk_id"], "quote": "用于保存项目资料"}]
            output["text"] = json.dumps(raw)
            return output
    repo = Repository()
    response = run(GroundedChatService(repo, Search(), InvalidRuntime()))
    assert response["state"] == "failed" and response["result"] is None
    assert repo.finished == 0 and "RAW_REFUSAL_SENTINEL" not in str(repo.messages)


def test_reviewer_rollback_old_strict_api_rejects_new_field():
    old = subprocess.check_output(["git", "show", "52308ff603bcec2bbca07af3b755135d7aa200bf:apps/api/vka_api/chat_models.py"], cwd=ROOT, text=True)
    namespace = {"__name__": "reviewer_old_api"}
    exec(compile(old, "baseline_chat_models.py", "exec"), namespace)
    response = run(GroundedChatService(Repository(), Search(), Runtime()))
    result = response["result"]
    Answer.model_validate(result)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        namespace["Answer"].model_validate(result)
    legacy = copy.deepcopy(result)
    legacy.pop("evidence_assessment")
    namespace["Answer"].model_validate(legacy)
