"""Local privacy HTTP transport and exact irreversible confirmation."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_workspace import TOKEN, config
from vka_api.main import create_app
from vka_core.privacy import RETAINED, canonical_hash
from vka_core.queue import QueueError

BASE = "/v1/topics/topic"
HEADERS = {"Authorization": "Bearer " + TOKEN}
KEY = str(uuid4())
DIGEST = "a" * 64


@pytest.fixture
def client(tmp_path):
    (tmp_path / "index.html").write_text("synthetic")
    app = create_app(config(tmp_path))
    app.state.privacy_repository = Mock()
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 45000)) as c:
        yield c, app.state.privacy_repository


def receipt():
    return dict(
        topic_id="topic",
        key=KEY,
        state="purged",
        purged_at="2026-11-05T15:00:00+00:00",
        retained=list(RETAINED),
        backup_cleanup_required=True,
    )


def body():
    return dict(key=KEY, expected_sha256=DIGEST, confirm_topic_id="topic", acknowledge_backups=True)


def test_privacy_explicit_post_and_original_key_recovery(client):
    c, repo = client
    repo.purge.return_value = receipt()
    result = c.post(BASE + "/privacy-purge", json=body(), headers=HEADERS)
    assert result.status_code == 200 and result.json() == receipt()
    repo.purge.assert_called_once_with("local", "topic", KEY, DIGEST, "topic", True)
    repo.get_purge.return_value = receipt()
    assert c.get(BASE + "/privacy-purge?key=" + KEY, headers=HEADERS).json() == receipt()
    assert repo.purge.call_count == 1


@pytest.mark.parametrize(
    "change",
    [
        {"confirm_topic_id": "other"},
        {"acknowledge_backups": False},
        {"acknowledge_backups": 1},
        {"acknowledge_backups": "true"},
        {"expected_sha256": DIGEST + "\n"},
        {"expected_sha256": "A" * 64},
        {"key": "not-uuid"},
        {"key": KEY.upper()},
        {"owner_id": "other"},
        {"purge_everything": True},
    ],
)
def test_privacy_bad_confirmation_never_writes(client, change):
    c, repo = client
    assert c.post(BASE + "/privacy-purge", json=body() | change, headers=HEADERS).status_code == 422
    repo.purge.assert_not_called()


@pytest.mark.parametrize(
    "path", ["/privacy-preview", "/privacy-manifest", "/privacy-purge?key=" + KEY]
)
def test_privacy_read_requires_local_auth_and_no_body(client, path):
    c, repo = client
    assert c.get(BASE + path).status_code == 401
    assert (
        c.get(BASE + path, headers=HEADERS | {"Origin": "https://evil.invalid"}).status_code == 403
    )
    assert c.request("GET", BASE + path, content="{}", headers=HEADERS).status_code == 400
    assert not repo.mock_calls


@pytest.mark.parametrize("query", ["", "?key=bad", "?key=" + KEY + "&key=" + KEY, "?owner=other"])
def test_privacy_recovery_rejects_ambiguous_query(client, query):
    c, repo = client
    assert c.get(BASE + "/privacy-purge" + query, headers=HEADERS).status_code == 400
    repo.get_purge.assert_not_called()


def test_privacy_unknown_commit_only_recovers_same_key(client):
    c, repo = client
    repo.purge.side_effect = QueueError("private DSN must not escape")
    value = c.post(BASE + "/privacy-purge", json=body(), headers=HEADERS)
    assert value.status_code == 503 and value.json() == {
        "error": {"code": "storage_outcome_unknown"}
    }
    repo.get_purge.return_value = receipt()
    assert c.get(BASE + "/privacy-purge?key=" + KEY, headers=HEADERS).status_code == 200
    assert repo.purge.call_count == 1


@pytest.mark.parametrize(
    "changed", [{"topic_id": "other"}, {"key": str(uuid4())}, {"private": "secret"}]
)
def test_privacy_malformed_or_other_identity_receipt_rejected(client, changed):
    c, repo = client
    repo.purge.return_value = receipt() | changed
    r = c.post(BASE + "/privacy-purge", json=body(), headers=HEADERS)
    assert r.status_code == 500 and "secret" not in r.text


def test_privacy_manifest_is_bound_to_owner_and_hash(client):
    c, repo = client
    value = dict(
        schema_version=1,
        instance_id=str(uuid4()),
        owner_id="local",
        topic_id="topic",
        key=KEY,
        purged_at="2026-11-05T15:00:00+00:00",
    )
    signed = value | {"manifest_sha256": canonical_hash(value)}
    repo.manifest.return_value = signed
    assert c.get(BASE + "/privacy-manifest", headers=HEADERS).json() == signed
    other = value | {"owner_id": "other"}
    repo.manifest.return_value = other | {"manifest_sha256": canonical_hash(other)}
    assert c.get(BASE + "/privacy-manifest", headers=HEADERS).status_code == 500
    repo.manifest.return_value = signed | {"manifest_sha256": "f" * 64}
    assert c.get(BASE + "/privacy-manifest", headers=HEADERS).status_code == 500
