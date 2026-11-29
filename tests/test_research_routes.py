"""Automatic grants on the real ASGI boundary with synthetic storage replies."""

from copy import deepcopy
from unittest.mock import Mock

import pytest
from test_source_routes import BASE, OWNER, TASK, assert_error, receipt
from test_source_routes import routes as source_routes
from vka_api.research_routes import router
from vka_core.queue import QueueError
from vka_core.research import ResearchError, ResearchRepository
from vka_core.vector_store import TopicPurged

RUN = "22222222-2222-4222-8222-222222222222"


def body():
    return dict(
        enabled=True,
        partial_answers_enabled=False,
        expected_revision=0,
        urls=["https://example.org/a"],
        max_runs=2,
        per_run_request_limit=3,
        total_request_limit=6,
        run_seconds=90,
        ttl_seconds=300,
    )


def policy():
    return dict(
        enabled=True,
        live=True,
        revision=1,
        urls=["https://example.org/a"],
        max_runs=2,
        per_run_request_limit=3,
        total_request_limit=6,
        run_seconds=90,
        expires_at="2030-01-01T00:00:00+00:00",
        started_runs=0,
        allocated_requests=0,
        trigger="no_candidates",
        discovery="registered_urls",
        max_rounds=1,
        model_calls=0,
    )


def run():
    job = receipt()
    job["supplement"] = dict(
        question="合成问题", gap_kind="missing_evidence", request_limit=3, run_seconds=90
    )
    return dict(
        run_id=RUN,
        response_id=TASK,
        policy_revision=1,
        decision="queued",
        reason=None,
        created_at="2026-11-06T00:00:00+00:00",
        collection=job,
    )


@pytest.fixture
def routes():
    for app, client, _, config in source_routes.__wrapped__():
        app.include_router(router)
        repo = Mock(spec=ResearchRepository)
        app.state.research_repository = repo
        repo.get_research_policy.return_value = policy()
        repo.set_research_policy.return_value = policy()
        repo.runs.return_value = dict(runs=[run()], has_more=False)
        repo.response_run.return_value = dict(run=run())
        repo.cancel_run.return_value = dict(run=run())
        yield app, client, repo, config


def test_explicit_grant_and_only_read_recovery(routes):
    _, client, repo, _ = routes
    response = client.put(BASE + "/research-policy", json=body())
    assert response.status_code == 200 and response.json() == policy()
    repo.set_research_policy.assert_called_once_with(OWNER, "topic-one", **body())
    assert client.get(BASE + "/research-policy").json() == policy()
    assert client.get(BASE + "/research-runs").json() == dict(runs=[run()], has_more=False)
    response = client.get(BASE + f"/responses/{TASK}/research")
    assert response.json() == dict(run=run())
    assert response.headers["cache-control"] == "no-store"
    repo.response_run.assert_called_once_with(OWNER, "topic-one", TASK)
    assert not repo.trigger_connected.called
    assert client.post(BASE + f"/research-runs/{RUN}/cancel", json={}).json() == dict(run=run())
    repo.cancel_run.assert_called_once_with(OWNER, "topic-one", RUN)


def test_partial_answer_research_requires_an_explicit_grant(routes):
    _, client, repo, _ = routes
    grant = body() | {"partial_answers_enabled": True}
    expanded = policy() | {"trigger": "no_candidates_or_partially_answered"}
    repo.set_research_policy.return_value = expanded
    response = client.put(BASE + "/research-policy", json=grant)
    assert response.status_code == 200 and response.json() == expanded
    repo.set_research_policy.assert_called_once_with(OWNER, "topic-one", **grant)

    # Existing clients omit the new field; this remains the old, narrower grant.
    repo.set_research_policy.reset_mock()
    repo.set_research_policy.return_value = policy()
    legacy = body()
    legacy.pop("partial_answers_enabled")
    response = client.put(BASE + "/research-policy", json=legacy)
    assert response.status_code == 200
    assert response.json()["trigger"] == "no_candidates"
    repo.set_research_policy.assert_called_once_with(
        OWNER, "topic-one", partial_answers_enabled=False, **legacy
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("enabled", 1),
        ("enabled", False),
        ("expected_revision", True),
        ("expected_revision", -1),
        ("max_runs", 6),
        ("max_runs", 0),
        ("per_run_request_limit", 21),
        ("per_run_request_limit", 7),
        ("total_request_limit", 2),
        ("run_seconds", 29),
        ("run_seconds", 601),
        ("ttl_seconds", 86401),
        ("ttl_seconds", 0),
        ("urls", []),
        ("urls", ["https://127.0.0.1/a"]),
        ("urls", ["https://example.org/a"] * 2),
        ("urls", ["http://example.org/a"]),
        ("owner_id", "other"),
    ],
)
def test_invalid_grants_never_call_repository(routes, field, value):
    _, client, repo, _ = routes
    assert_error(
        client.put(BASE + "/research-policy", json=body() | {field: value}), 422, "invalid_body"
    )
    assert not repo.set_research_policy.called


def test_put_transport_and_ambiguous_json_rejected(routes):
    _, client, repo, _ = routes
    assert_error(
        client.put(BASE + "/research-policy", content="{}", headers={"content-type": "text/plain"}),
        415,
        "unsupported_media_type",
    )
    assert_error(
        client.put(
            BASE + "/research-policy",
            content='{"enabled":true,"enabled":false}',
            headers={"content-type": "application/json"},
        ),
        400,
        "invalid_json",
    )
    assert_error(client.put(BASE + "/research-policy?extra=1", json=body()), 400, "invalid_query")
    assert not repo.set_research_policy.called


@pytest.mark.parametrize(
    "code,status", [("version_conflict", 409), ("authorization_required", 403), ("not_found", 404)]
)
def test_domain_rejection(routes, code, status):
    _, client, repo, _ = routes
    repo.set_research_policy.side_effect = ResearchError(code)
    assert_error(client.put(BASE + "/research-policy", json=body()), status, code)


def test_unknown_no_internal_retry_and_closed_topic(routes):
    _, client, repo, _ = routes
    repo.set_research_policy.side_effect = QueueError("private-storage-info")
    assert_error(client.put(BASE + "/research-policy", json=body()), 503, "storage_outcome_unknown")
    assert repo.set_research_policy.call_count == 1
    repo.get_research_policy.side_effect = TopicPurged()
    assert_error(client.get(BASE + "/research-policy"), 410, "topic_purged")


@pytest.mark.parametrize(
    "mutation",
    ["extra", "quota", "constant", "invalid_time", "url", "disabled_live", "inconsistent_trigger"],
)
def test_invalid_policy_reply_fails_closed(routes, mutation):
    _, client, repo, _ = routes
    changes = {
        "extra": {"secret": "private"},
        "quota": {"allocated_requests": 7},
        "constant": {"model_calls": True},
        "invalid_time": {"expires_at": "2030-01-01"},
        "url": {"urls": ["https://127.0.0.1/"]},
        "disabled_live": {"enabled": False},
        "inconsistent_trigger": {"trigger": "unknown"},
    }
    repo.get_research_policy.return_value = policy() | changes[mutation]
    assert_error(client.get(BASE + "/research-policy"), 500, "operation_failed")


def test_saved_response_and_cancel_binding_are_checked(routes):
    _, client, repo, _ = routes
    repo.response_run.return_value = {"run": run() | {"response_id": RUN}}
    assert_error(client.get(BASE + f"/responses/{TASK}/research"), 500, "operation_failed")
    repo.cancel_run.return_value = {"run": run() | {"run_id": TASK}}
    assert_error(
        client.post(BASE + f"/research-runs/{RUN}/cancel", json={}), 500, "operation_failed"
    )
    assert_error(
        client.post(BASE + f"/research-runs/{RUN}/cancel", json={"owner": "other"}),
        422,
        "invalid_body",
    )
    assert repo.cancel_run.call_count == 1
    for path in ["/research-policy", "/research-runs", f"/responses/{TASK}/research"]:
        assert_error(client.request("GET", BASE + path, content="{}"), 400, "body_not_allowed")


def test_missing_and_stopped_outcomes(routes):
    _, client, repo, _ = routes
    repo.response_run.return_value = {"run": None}
    assert client.get(BASE + f"/responses/{TASK}/research").json() == {"run": None}
    stopped = deepcopy(run()) | {
        "decision": "stopped",
        "reason": "budget_exhausted",
        "collection": None,
    }
    repo.response_run.return_value = {"run": stopped}
    assert client.get(BASE + f"/responses/{TASK}/research").json() == {"run": stopped}


def test_actual_factory_shares_sources_gate_and_chat_hook(tmp_path):
    from fastapi.testclient import TestClient
    from test_workspace import config
    from vka_api.main import create_app

    (tmp_path / "index.html").write_text("synthetic")
    for enabled in (False, True):
        app = create_app(config(tmp_path, api_chat_enabled=True, api_sources_enabled=enabled))
        assert app.state.chat_repository.auto_research_enabled is enabled
        paths = app.openapi()["paths"]
        assert ("/v1/topics/{topic_id}/research-policy" in paths) is enabled
        if enabled:
            app.state.research_repository = Mock(spec=ResearchRepository)
            app.state.research_repository.get_research_policy.return_value = policy()
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)
        ) as client:
            assert client.get(BASE + "/research-policy").status_code == 401
            headers = {"Authorization": "Bearer " + app.state.settings.api_token.get_secret_value()}
            assert client.get(BASE + "/research-policy", headers=headers).status_code == (
                200 if enabled else 404
            )


@pytest.mark.parametrize(
    ("state", "status", "outcome"),
    [
        ("succeeded", "answered", "citations_validated"),
        ("succeeded", "conflicting_evidence", "possible_conflict"),
        ("succeeded", "insufficient_evidence", "model_abstained"),
        ("failed", "partially_answered", "citations_validated"),
        ("unknown", "partially_answered", "citations_validated"),
    ],
)
def test_ineligible_saved_response_never_reaches_research_policy(state, status, outcome):
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = {
        "state": state,
        "question": "周日开放吗？",
        "result": {
            "status": status,
            "evidence_assessment": {"outcome": outcome, "provided_count": 2},
        },
    }
    ResearchRepository("host=localhost dbname=test user=test").trigger_connected(
        conn, OWNER, "topic-one", TASK
    )
    conn.execute.assert_called_once()
