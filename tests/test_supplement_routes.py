"""Supplement request bounds on the actual local ASGI boundary."""

import pytest
from test_source_routes import BASE, OWNER, assert_error, receipt
from test_source_routes import routes as original_routes
from vka_core.source_jobs import SourceJobError, supplement_spec


@pytest.fixture
def routes():
    yield from original_routes.__wrapped__()


def body():
    return dict(
        key="gap-1",
        question="青岚资料室周六几点开放？",
        gap_kind="missing_evidence",
        urls=["https://example.org/hours"],
        request_limit=3,
        run_seconds=90,
    )


def job():
    value = receipt()
    spec, meta = supplement_spec(**{k: v for k, v in body().items() if k != "key"})
    value.update(source_ids=[spec[0]["source_id"]], supplement=meta)
    return value


def test_submit_and_recovery_keep_metadata_without_outbound(routes):
    _, client, repo, _ = routes
    repo.submit_supplement.return_value = job()
    request = body()
    request["question"] = "  " + request["question"] + "  "
    response = client.post(BASE + "/supplements", json=request)
    assert response.status_code == 202
    assert response.json() == {"job": job()}
    repo.submit_supplement.assert_called_once_with(OWNER, "topic-one", **body())
    assert not repo.submit_urls.called
    repo.get_source_by_key.return_value = job()
    assert client.get(BASE + "/collections/by-key/gap-1").json() == response.json()


@pytest.mark.parametrize(
    "field,value",
    [
        ("question", ""),
        ("question", "  "),
        ("question", "a\nb"),
        ("question", "a" * 2001),
        ("question", "\nabc\n"),
        ("question", "x\x85"),
        ("gap_kind", "low_similarity"),
        ("gap_kind", None),
        ("request_limit", 0),
        ("request_limit", 21),
        ("request_limit", True),
        ("request_limit", "3"),
        ("request_limit", 1.0),
        ("run_seconds", 29),
        ("run_seconds", 601),
        ("run_seconds", False),
        ("urls", []),
        ("urls", ["http://example.org/a"]),
        ("urls", ["https://127.0.0.1/a"]),
        ("urls", ["https://example.org/a#x"]),
        ("urls", ["https://example.org/a"] * 2),
        ("urls", ["https://EXAMPLE.org/a", "https://example.org/a"]),
        ("urls", ["https://example.org/" + "x" * 2048]),
        ("urls", ["https://example.org/" + str(i) for i in range(6)]),
        ("key", "bad key"),
        ("extra", "hidden"),
    ],
)
def test_reject_invalid_plan_before_repository(routes, field, value):
    _, client, repo, _ = routes
    assert_error(
        client.post(BASE + "/supplements", json=dict(body(), **{field: value})), 422, "invalid_body"
    )
    assert not repo.submit_supplement.called


def test_budget_cannot_be_less_than_targets(routes):
    _, client, repo, _ = routes
    request = dict(body(), urls=["https://example.org/a", "https://example.org/b"], request_limit=1)
    assert_error(client.post(BASE + "/supplements", json=request), 422, "invalid_body")
    assert not repo.submit_supplement.called


@pytest.mark.parametrize(
    "code,status",
    [
        ("authorization_required", 403),
        ("host_denied", 403),
        ("idempotency_conflict", 409),
        ("snapshot_stale", 409),
        ("pending_limit", 429),
    ],
)
def test_domain_rejections_are_static(routes, code, status):
    _, client, repo, _ = routes
    repo.submit_supplement.side_effect = SourceJobError(code)
    assert_error(client.post(BASE + "/supplements", json=body()), status, code)


def test_unchanged_is_stop_not_answer(routes):
    _, client, repo, _ = routes
    expected = dict(job(), state="succeeded", phase="no_new_information")
    repo.submit_supplement.return_value = expected
    assert client.post(BASE + "/supplements", json=body()).json() == {"job": expected}
    repo.get_source_by_key.return_value = dict(expected, phase="index_stale")
    response = client.get(BASE + "/collections/by-key/gap-1")
    assert response.status_code == 200 and response.json()["job"]["phase"] == "index_stale"


@pytest.mark.parametrize(
    "mutation",
    [
        {"supplement": None},
        {"state": "running"},
        {"error_code": "cancelled"},
        {"request_count": 4},
        {"phase": "complete"},
    ],
)
def test_invalid_receipt_fails_closed(routes, mutation):
    _, client, repo, _ = routes
    repo.submit_supplement.return_value = dict(job(), state="succeeded", phase="no_new_information")
    repo.submit_supplement.return_value.update(mutation)
    assert_error(client.post(BASE + "/supplements", json=body()), 500, "operation_failed")


def test_bearer_and_query_guards(routes):
    _, client, repo, _ = routes
    assert_error(
        client.post(BASE + "/supplements", json=body(), headers={"Authorization": ""}),
        401,
        "unauthorized",
    )
    assert_error(client.post(BASE + "/supplements?ignored=1", json=body()), 400, "invalid_query")
    assert not repo.submit_supplement.called


def test_core_validation_independent_of_http():
    original = {k: v for k, v in body().items() if k != "key"}
    a, meta = supplement_spec(**original)
    b, _ = supplement_spec(**dict(original, urls=["https://EXAMPLE.org/hours"]))
    assert a == b and len(a[0]["source_id"]) == 68 and meta["question"] == body()["question"]
    for update in [
        dict(request_limit=True),
        dict(run_seconds=29),
        dict(question="\na"),
        dict(gap_kind="low_similarity"),
        dict(urls=[]),
        dict(question=""),
        dict(urls=["https://example.org/a", "https://example.org/a"]),
    ]:
        with pytest.raises(ValueError):
            supplement_spec(**dict(original, **update))
