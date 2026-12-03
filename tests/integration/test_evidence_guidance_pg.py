"""Real PG/API/SDK/billing. Synthetic vectors and MockTransport only, no external IO."""

import json

import psycopg
import pytest
from test_chat_http_pg import BASE, ask, grant
from test_chat_http_pg import api as api
from vka_core.chat_contracts import INSUFFICIENT_ANSWERS


def assert_durable_surfaces(api, response):
    _, client, cid, calls, _, dsn = api
    rid, result = response["response_id"], response["result"]
    before = len(calls)
    replay = ask(api, question=response["question"])
    assert replay.status_code == 200, replay.text
    assert replay.json()["response"] == response
    for path in (
        f"{BASE}/responses/{rid}",
        f"{BASE}/conversations/{cid}/responses/by-key?key=question-1",
    ):
        receipt = client.get(path)
        assert receipt.status_code == 200, receipt.text
        assert receipt.json()["response"] == response
    snapshot = client.get(f"{BASE}/responses/{rid}/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["response"] == response
    assert snapshot.json()["text"] == result["answer"]
    events = client.get(f"{BASE}/responses/{rid}/events?after={rid}:1:0")
    assert events.status_code == 200, events.text
    rows = [json.loads(line[6:]) for line in events.text.splitlines() if line.startswith("data: ")]
    assert [r["kind"] for r in rows] == ["started", "text", "terminal"]
    assert rows[1]["text"] == result["answer"]
    history = client.get(f"{BASE}/conversations/{cid}/history").json()["messages"]
    assert history[-1]["text"] == result["answer"]
    with psycopg.connect(dsn) as conn:
        saved = conn.execute(
            "SELECT result FROM vka_chat.responses WHERE response_id=%s", (rid,)
        ).fetchone()[0]
    assert saved == result
    assert len(calls) == before


def test_model_refusal_canonicalized_before_history_events_and_billing(api):
    _, client, _, calls, behavior, _ = api
    grant(api)
    behavior["mode"] = "abstained"
    receipt = ask(api)
    assert receipt.status_code == 200, receipt.text
    response = receipt.json()["response"]
    assert response["state"] == "succeeded", response
    result = response["result"]
    assert result["evidence_assessment"] == {"outcome": "model_abstained", "provided_count": 1}
    assert result["answer"] == INSUFFICIENT_ANSWERS["model_abstained"]
    assert result["citations"] == [] and len(calls) == 1
    assert result["usage"] == {"input_tokens": 100, "output_tokens": 40}
    assert_durable_surfaces(api, response)
    ledger = client.get(BASE + "/model-policy").json()
    assert ledger["spent"] == 78 and ledger["reserved"] == 0
    operations = client.get(BASE + "/model-operations").json()["operations"]
    assert len(operations) == 1 and operations[0]["state"] == "settled"
    assert "火星" not in json.dumps(response, ensure_ascii=False)


def test_empty_retrieval_uses_no_grant_no_model_no_bill(api, monkeypatch):
    app, client, _, calls, _, _ = api
    original = app.state.search_service.search

    def empty(*args, **kwargs):
        return {**original(*args, **kwargs), "evidence": []}

    monkeypatch.setattr(app.state.search_service, "search", empty)
    receipt = ask(api)
    assert receipt.status_code == 200, receipt.text
    response = receipt.json()["response"]
    assert response["state"] == "succeeded", response
    result = response["result"]
    assert result["evidence_assessment"] == {"outcome": "no_candidates", "provided_count": 0}
    assert result["answer"] == INSUFFICIENT_ANSWERS["no_candidates"]
    assert result["model_id"] is None
    assert result["usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert_durable_surfaces(api, response)
    ledger = client.get(BASE + "/model-policy").json()
    assert ledger["grant"] is None and ledger["spent"] == ledger["reserved"] == 0
    assert client.get(BASE + "/model-operations").json()["operations"] == []
    assert calls == []


def test_answered_metadata_records_supplied_chunks_not_semantic_confidence(api):
    grant(api)
    receipt = ask(api)
    assert receipt.status_code == 200
    response = receipt.json()["response"]
    assert response["result"]["evidence_assessment"] == {
        "outcome": "citations_validated",
        "provided_count": 1,
    }
    assert_durable_surfaces(api, response)


@pytest.mark.parametrize("change", ["memory", "source", "expired_grant"])
def test_model_refusal_still_rejects_stale_delivery_without_regeneration(api, change):
    _, client, _, calls, behavior, dsn = api
    grant(api)
    behavior["mode"] = "abstained"
    response = ask(api).json()["response"]
    assert response["state"] == "succeeded"
    rid = response["response_id"]
    if change == "memory":
        receipt = client.post(
            "/v1/memories",
            json={
                "topic_id": None,
                "key": "style",
                "value": "简洁中文",
                "expected_version": 0,
            },
        )
        assert receipt.status_code == 200, receipt.text
    elif change == "source":
        from vka_core.index_lifecycle import IndexRepository

        IndexRepository(dsn).delete_source("owner", "topic", "pg")
    else:
        with psycopg.connect(dsn) as conn:
            conn.execute(
                "UPDATE vka_billing.grants SET expires_at=clock_timestamp()-interval '1 second'"
            )
    for suffix in ("", "/snapshot", f"/events?after={rid}:1:0"):
        value = client.get(f"{BASE}/responses/{rid}{suffix}")
        assert value.status_code == 409, value.text
        assert "已检索到资料片段" not in value.text
    assert ask(api).status_code == 409
    assert len(calls) == 1


def test_legacy_result_does_not_invent_metadata_or_mutate_stored_json(api):
    grant(api)
    _, client, _, calls, behavior, dsn = api
    behavior["mode"] = "abstained"
    response = ask(api).json()["response"]
    rid = response["response_id"]
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE vka_chat.responses SET result=result-'evidence_assessment' "
            "WHERE response_id=%s",
            (rid,),
        )
    value = client.get(f"{BASE}/responses/{rid}")
    assert value.status_code == 200, value.text
    assert value.json()["response"]["result"]["evidence_assessment"] is None
    assert value.json()["response"]["result"]["answer"] == response["result"]["answer"]
    with psycopg.connect(dsn) as conn:
        saved = conn.execute(
            "SELECT result FROM vka_chat.responses WHERE response_id=%s", (rid,)
        ).fetchone()[0]
    assert "evidence_assessment" not in saved and len(calls) == 1


def test_inconsistent_saved_metadata_is_not_delivered_on_any_current_surface(api):
    grant(api)
    _, client, _, calls, _, dsn = api
    response = ask(api).json()["response"]
    rid = response["response_id"]
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE vka_chat.responses SET result=jsonb_set(result, "
            "'{evidence_assessment,provided_count}', '0') WHERE response_id=%s",
            (rid,),
        )
    for suffix in ("", "/snapshot", f"/events?after={rid}:1:0"):
        value = client.get(f"{BASE}/responses/{rid}{suffix}")
        assert value.status_code == 503, value.text
        assert "PostgreSQL保存" not in value.text
    assert ask(api).status_code == 503 and len(calls) == 1


def test_dev082_time_refusal_persisted_and_replayed(api):
    _, _, _, calls, behavior, _ = api
    grant(api)
    behavior["mode"] = "unsupported_time"
    receipt = ask(api, question="项目资料几点开放？")
    assert receipt.status_code == 200, receipt.text
    response = receipt.json()["response"]
    assert response["state"] == "succeeded", response
    result = response["result"]
    assert result["evidence_assessment"] == {"outcome": "time_unverified", "provided_count": 1}
    assert result["status"] == "insufficient_evidence" and result["citations"] == []
    assert result["answer"] == INSUFFICIENT_ANSWERS["time_unverified"]
    assert "19:35" not in result["answer"] and result["model_id"] == "deepseek-flash"
    assert result["usage"] == {"input_tokens": 100, "output_tokens": 40} and len(calls) == 1
    assert_durable_surfaces(api, response)
