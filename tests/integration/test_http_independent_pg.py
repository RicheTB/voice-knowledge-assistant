"""Franklin independent PG regressions; integrated by main using the guarded fixture.

Uses repository's guarded pg_dsn fixture: private /private/tmp/vka-pg-*/socket,
marker file, and fresh per-test database. Never pass a user database.
"""

import base64
import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core.config import Settings
from vka_core.import_jobs import ImportRepository

TOKEN = "independent_synthetic_pg_token_0123456789"
PATH = "/v1/topics/topic/imports"
BODY = {
    "key": "same-key",
    "documents": [
        {
            "source_id": "s",
            "filename": "s.txt",
            "content_base64": base64.b64encode(b"synthetic PG review").decode(),
        }
    ],
}


@pytest.fixture
def api(pg_dsn, monkeypatch, tmp_path):
    for name in tuple(os.environ):
        if name.upper().startswith("VKA_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    repo = ImportRepository(pg_dsn)
    repo.migrate()
    app = create_app(
        Settings(_env_file=None, api_imports_enabled=True, api_token=TOKEN, database_url=pg_dsn)
    )
    with TestClient(
        app,
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 123),
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield client, repo


@pytest.mark.parametrize("terminal", ["cancelled", "retry_exhausted"])
def test_terminal_pg_codes_survive_id_key_and_replay(api, pg_dsn, terminal):
    c, repo = api
    submitted = c.post(PATH, json=BODY)
    assert submitted.status_code == 202
    task_id = submitted.json()["job"]["task_id"]
    if terminal == "cancelled":
        response = c.post(PATH + "/" + task_id + "/cancel")
        assert response.status_code == 200 and response.json()["cancelled"]
        state = "cancelled"
    else:
        # Modify only this fixture's newly created private test database.
        with psycopg.connect(pg_dsn) as conn:
            conn.execute(
                "UPDATE vka_queue.tasks SET "
                "deadline_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                (task_id,),
            )
        assert repo.recover_imports() == 1
        state = "failed"
    by_id = c.get(PATH + "/" + task_id)
    by_key = c.get(PATH, params={"key": "same-key"})
    replay = c.post(PATH, json=BODY)
    assert [by_id.status_code, by_key.status_code, replay.status_code] == [200, 200, 202]
    assert by_id.json() == by_key.json() == replay.json()
    assert by_id.json()["job"]["state"] == state
    assert by_id.json()["job"]["error_code"] == terminal
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.tasks").fetchone() == (1,)
        assert conn.execute(
            "SELECT payload FROM vka_queue.import_jobs WHERE task_id=%s", (task_id,)
        ).fetchone() == (None,)


def test_deferred_commit_failure_unknown_then_same_key_retry(api, pg_dsn):
    c, repo = api
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_queue.review_commit_fail() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'synthetic private commit sentinel'; END; $$"
        )
        conn.execute(
            "CREATE CONSTRAINT TRIGGER review_commit_fail AFTER INSERT ON vka_queue.tasks "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION vka_queue.review_commit_fail()"
        )
    failure = c.post(PATH, json=BODY)
    assert failure.status_code == 503
    assert failure.json() == {"error": {"code": "storage_outcome_unknown"}}
    assert c.get(PATH, params={"key": "same-key"}).status_code == 404
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.tasks").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM vka_queue.import_jobs").fetchone() == (0,)
        conn.execute("DROP TRIGGER review_commit_fail ON vka_queue.tasks")
    recovered = c.post(PATH, json=BODY)
    assert recovered.status_code == 202
    assert c.post(PATH, json=BODY).json() == recovered.json()
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.tasks").fetchone() == (1,)
