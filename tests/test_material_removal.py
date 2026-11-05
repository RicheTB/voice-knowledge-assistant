"""HTTP boundary for ordinary logical removal; no external service or database."""
# ruff: noqa: F811

import pytest
from test_workspace import TOKEN, client  # noqa: F401
from vka_core.queue import QueueError
from vka_core.workspace import WorkspaceError

BASE = "/v1/topics/topic/sources/doc"
DIGEST = "a" * 64
HEADERS = {"Authorization": "Bearer " + TOKEN}


def receipt(removed=True, state="empty"):
    return dict(
        source_id="doc",
        version_sha256=DIGEST,
        removed=removed,
        retention="audit_retained",
        index_state=state,
        index=None,
    )


def test_exact_version_remove_then_read_only_recovery(client):
    c, repo = client
    repo.remove_source.return_value = receipt()
    result = c.post(BASE + "/remove", json={"expected_version_sha256": DIGEST}, headers=HEADERS)
    assert result.status_code == 200 and result.json() == receipt()
    repo.remove_source.assert_called_once_with("local", "topic", "doc", DIGEST)
    repo.source_removal.return_value = receipt()
    result = c.get(BASE + "/removal?version_sha256=" + DIGEST, headers=HEADERS)
    assert result.status_code == 200 and result.json() == receipt()
    repo.source_removal.assert_called_once_with("local", "topic", "doc", DIGEST)
    assert repo.remove_source.call_count == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        None,
        [],
        {"expected_version_sha256": "b" * 63},
        {"expected_version_sha256": DIGEST + "\n"},
        {"expected_version_sha256": "A" * 64},
        {"expected_version_sha256": 42},
        {"expected_version_sha256": DIGEST, "owner_id": "other"},
        {"expected_version_sha256": DIGEST, "purge": True},
    ],
)
def test_invalid_remove_body_never_writes(client, body):
    c, repo = client
    result = c.post(BASE + "/remove", json=body, headers=HEADERS)
    assert result.status_code in {400, 422}
    repo.remove_source.assert_not_called()


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?x=1",
        "?version_sha256=bad",
        "?version_sha256=" + DIGEST + "%0A",
        "?version_sha256=" + DIGEST + "&version_sha256=" + DIGEST,
        "?version_sha256=" + DIGEST + "&owner=other",
    ],
)
def test_recovery_query_is_exact(client, query):
    c, repo = client
    assert c.get(BASE + "/removal" + query, headers=HEADERS).status_code == 400
    repo.source_removal.assert_not_called()


@pytest.mark.parametrize("method", ["post", "get"])
def test_token_host_origin_boundaries_remain_enforced(client, method):
    c, repo = client
    path = BASE + ("/remove" if method == "post" else "/removal?version_sha256=" + DIGEST)
    kwargs = {"json": {"expected_version_sha256": DIGEST}} if method == "post" else {}
    assert getattr(c, method)(path, **kwargs).status_code == 401
    for extra in ({"Origin": "https://evil.invalid"}, {"Host": "evil.invalid"}):
        assert getattr(c, method)(path, headers={**HEADERS, **extra}, **kwargs).status_code == 403
    repo.remove_source.assert_not_called()
    repo.source_removal.assert_not_called()


@pytest.mark.parametrize("code,status", [("not_found", 404), ("version_conflict", 409)])
def test_version_and_scope_errors_are_static(client, code, status):
    c, repo = client
    repo.remove_source.side_effect = WorkspaceError(code)
    result = c.post(BASE + "/remove", json={"expected_version_sha256": DIGEST}, headers=HEADERS)
    assert result.status_code == status and result.json() == {"error": {"code": code}}


def test_unknown_mutation_does_not_report_success_and_get_does_not_reissue(client):
    c, repo = client
    repo.remove_source.side_effect = QueueError("secret database detail")
    result = c.post(BASE + "/remove", json={"expected_version_sha256": DIGEST}, headers=HEADERS)
    assert result.status_code == 503
    assert result.json() == {"error": {"code": "storage_outcome_unknown"}}
    repo.source_removal.return_value = receipt()
    assert c.get(BASE + "/removal?version_sha256=" + DIGEST, headers=HEADERS).status_code == 200
    assert repo.remove_source.call_count == 1


def test_response_whitelist_rejects_unexpected_private_fields(client):
    c, repo = client
    repo.remove_source.return_value = {**receipt(), "raw": "private text"}
    result = c.post(BASE + "/remove", json={"expected_version_sha256": DIGEST}, headers=HEADERS)
    assert result.status_code == 500 and "private" not in result.text
