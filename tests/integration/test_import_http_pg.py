"""HTTP adapter against real isolated PG; vectors here are explicitly synthetic."""

import base64
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core.config import Settings
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError

TOKEN = "synthetic-local-http-token_1234567890"
PATH = "/v1/topics/topic/imports"


def body(key="one", raw="合成资料：持久队列保存在PostgreSQL。".encode()):
    return {
        "key": key,
        "documents": [
            {
                "source_id": "a",
                "filename": "a.txt",
                "content_base64": base64.b64encode(raw).decode(),
            }
        ],
    }


@pytest.fixture
def api(pg_dsn):
    repo = ImportRepository(pg_dsn)
    repo.migrate()
    app = create_app(
        Settings(
            api_imports_enabled=True, api_token=TOKEN, api_owner_id="owner", database_url=pg_dsn
        )
    )
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1000),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield client, repo, app


def test_http_canonical_idempotency_recovery_and_owner_scope(api, pg_dsn):
    c, repo, app = api
    response = c.post(PATH, json=body(raw=b"a\r\nb"))
    assert response.status_code == 202, response.text
    job = response.json()["job"]
    assert job["owner_id"] == "owner" and job["state"] == "queued"
    assert c.post(PATH, json=body(raw=b"\xef\xbb\xbfa\nb")).json()["job"] == job
    assert c.get(PATH, params={"key": "one"}).json()["job"] == job
    assert c.get(PATH + "/" + job["task_id"]).json()["job"] == job
    assert c.post(PATH, json=body(raw=b"different")).status_code == 409
    assert c.post(PATH, json=body() | {"owner": "other"}).status_code == 422
    assert c.get(PATH.replace("/topic/", "/other/") + "/" + job["task_id"]).status_code == 404
    assert repo.get_import("other", "topic", job["task_id"]) is None
    assert "normalized_text" not in response.text and "lease_token" not in response.text
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.tasks").fetchone() == (1,)
    assert response.headers["cache-control"] == "no-store"


def test_http_capacity_cancel_and_late_worker_result(api, pg_dsn):
    c, repo, app = api
    jobs = [c.post(PATH, json=body(str(n))).json()["job"] for n in range(4)]
    assert c.post(PATH, json=body("overflow")).status_code == 429
    claim = repo.claim_import("test")
    target = str(claim["id"])
    assert target in {j["task_id"] for j in jobs}
    assert c.post(PATH + "/" + target + "/cancel").json() == {"cancelled": True}
    assert c.post(PATH + "/" + target + "/cancel").json() == {"cancelled": True}
    assert c.post(PATH + "/" + str(uuid4()) + "/cancel").json() == {"cancelled": False}
    with pytest.raises(ImportJobError):
        repo.publish(claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023])
    assert c.post(PATH, json=body("overflow")).status_code == 202
    assert IndexRepository(pg_dsn).status("owner", "topic")["active_generation_id"] is None
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute(
            "SELECT payload FROM vka_queue.import_jobs WHERE task_id=%s", (target,)
        ).fetchone() == (None,)


def test_post_commit_reply_failure_is_unknown_and_recovered_by_same_key(api, monkeypatch):
    c, repo, app = api
    actual = app.state.import_repository.submit

    def commit_then_fail(*args):
        actual(*args)
        raise QueueError("private-secret-DSN")

    monkeypatch.setattr(app.state.import_repository, "submit", commit_then_fail)
    response = c.post(PATH, json=body())
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "storage_outcome_unknown"}}
    assert "private-secret" not in response.text
    job = c.get(PATH, params={"key": "one"}).json()["job"]
    monkeypatch.undo()
    assert c.post(PATH, json=body()).json()["job"] == job


def test_cancel_reply_failure_preserves_result_and_id(api, monkeypatch):
    c, repo, app = api
    job = c.post(PATH, json=body()).json()["job"]
    actual = app.state.import_repository.cancel_import

    def commit_then_fail(*args):
        actual(*args)
        raise QueueError("private-secret-DSN")

    monkeypatch.setattr(app.state.import_repository, "cancel_import", commit_then_fail)
    response = c.post(PATH + "/" + job["task_id"] + "/cancel")
    assert response.json() == {"error": {"code": "storage_outcome_unknown"}}
    assert c.get(PATH + "/" + job["task_id"]).json()["job"]["state"] == "cancelled"


def test_missing_migration_is_unavailable_never_automigrated(pg_dsn):
    app = create_app(Settings(api_imports_enabled=True, api_token=TOKEN, database_url=pg_dsn))
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1000),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as c:
        assert c.get(PATH, params={"key": "one"}).json() == {
            "error": {"code": "storage_unavailable"}
        }
        assert c.post(PATH, json=body()).json() == {"error": {"code": "storage_outcome_unknown"}}
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT to_regnamespace('vka_queue')").fetchone() == (None,)
