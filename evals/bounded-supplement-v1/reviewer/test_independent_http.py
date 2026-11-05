"""Supplement-specific transport, unknown-commit recovery and strict receipts."""
from copy import deepcopy

import pytest
from test_source_routes import BASE, assert_error, index_receipt
from test_supplement_routes import body, job
from test_supplement_routes import routes as original_routes
from vka_core.queue import QueueError


@pytest.fixture
def routes():
    yield from original_routes.__wrapped__()


def test_unknown_commit_uses_same_key_read_and_cancel_only(routes):
    _, client, repo, _ = routes
    repo.submit_supplement.side_effect = QueueError("synthetic unknown commit")
    assert_error(client.post(BASE + "/supplements", json=body()), 503, "storage_outcome_unknown")
    repo.get_source_by_key.return_value = job()
    recovered = client.get(BASE + "/collections/by-key/gap-1")
    assert recovered.status_code == 200 and recovered.json() == {"job": job()}
    response = client.post(BASE + "/collections/" + job()["task_id"] + "/cancel")
    assert response.status_code == 200
    assert repo.submit_supplement.call_count == 1
    assert repo.cancel_source.call_count == 1
    assert not repo.submit_urls.called


@pytest.mark.parametrize("headers,status,code", [
    ({"Host": "example.org"}, 403, "invalid_host"),
    ({"Origin": "https://example.org"}, 403, "invalid_origin"),
    ({"Content-Encoding": "gzip"}, 415, "unsupported_encoding"),
])
def test_supplement_transport_rejects_before_repository(routes, headers, status, code):
    _, client, repo, _ = routes
    assert_error(client.post(BASE + "/supplements", json=body(), headers=headers), status, code)
    assert not repo.submit_supplement.called


@pytest.mark.parametrize("mutation", [
    {"phase": "complete", "state": "succeeded", "index": None},
    {"phase": "no_new_information", "state": "running"},
    {"phase": "index_stale", "state": "succeeded", "error_code": "fetch_failed"},
    {"source_ids": [job()["source_ids"][0]] * 2},
    {"supplement": dict(job()["supplement"], extra="synthetic")},
    {"supplement": dict(job()["supplement"], request_limit=True)},
])
def test_recovery_rejects_malformed_supplement_receipts(routes, mutation):
    _, client, repo, _ = routes
    repo.get_source_by_key.return_value = dict(deepcopy(job()), **mutation)
    assert_error(client.get(BASE + "/collections/by-key/gap-1"), 500, "operation_failed")


def test_failed_child_cannot_be_reported_complete(routes):
    _, client, repo, _ = routes
    child = index_receipt()
    child.update(state="failed", error_code="encoding_failed")
    child["inputs"][0]["source_id"] = job()["source_ids"][0]
    repo.get_source_by_key.return_value = dict(job(), state="succeeded", phase="complete", index=child)
    assert_error(client.get(BASE + "/collections/by-key/gap-1"), 500, "operation_failed")
