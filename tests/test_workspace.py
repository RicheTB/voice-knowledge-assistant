"""Workspace shell and catalogue boundaries; synthetic stubs, no database."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from vka_api.main import create_app
from vka_core.config import Settings
from vka_core.queue import QueueError
from vka_core.workspace import WorkspaceError, topic_name

TOKEN = "workspace-synthetic-token_" * 2


def config(root, **extra):
    return Settings(
        **(
            dict(
                api_imports_enabled=True,
                api_search_enabled=True,
                api_workspace_enabled=True,
                api_token=TOKEN,
                web_dist=root,
                database_url="host=/private/tmp/unused user=test dbname=test",
                search_model_root=Path("/nonexistent/model"),
                search_assets=Path("/nonexistent/assets"),
            )
            | extra
        )
    )


@pytest.fixture
def client(tmp_path):
    (tmp_path / "index.html").write_text("<h1>synthetic workspace</h1>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/index-ab123.js").write_text("export const safe = true;")
    (tmp_path / "secret.txt").write_text("private content")
    app = create_app(config(tmp_path))
    app.state.workspace_repository = Mock()
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 45000)) as c:
        yield c, app.state.workspace_repository


def test_shell_is_public_but_business_routes_remain_private(client):
    c, _ = client
    for url in ("/app", "/app/", "/app/index.html", "/app/assets/index-ab123.js"):
        r = c.get(url)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
    assert not c.head("/app/").content
    assert c.get("/v1/topics").status_code == 401
    assert c.get("/v1/topics/x/jobs").status_code == 401
    for url in (
        "/app/secret.txt",
        "/app/assets/x.js.map",
        "/application",
        "/app/assets/%2e%2e/index.html",
    ):
        assert c.get(url).status_code == 404
    assert c.get("/app/?token=secret").status_code == 400
    assert c.request("GET", "/app/", content=b"secret").status_code == 400
    assert c.post("/app/").status_code == 405
    assert c.get("/app/", headers={"Origin": "https://evil.invalid"}).status_code == 403
    assert c.get("/app/", headers={"Host": "evil.invalid"}).status_code == 403


def test_file_symlink_cannot_escape_and_missing_build_is_static(client, tmp_path):
    c, _ = client
    (tmp_path / "assets/leak.js").symlink_to(tmp_path.parent / "outside.js")
    (tmp_path.parent / "outside.js").write_text("private content")
    r = c.get("/app/assets/leak.js")
    assert r.status_code == 503 and "private" not in r.text
    (tmp_path / "index.html").unlink()
    assert c.get("/app/").json() == {"error": {"code": "workspace_build_unavailable"}}


def test_factory_no_io_and_enable_requires_explicit_paths(monkeypatch):
    monkeypatch.setattr(Path, "resolve", Mock(side_effect=AssertionError("IO")))
    app = create_app(config(Path("/unused/dist")))
    assert "/v1/topics" in app.openapi()["paths"]
    assert not any(p.startswith("/app") for p in app.openapi()["paths"])
    assert "/v1/topics" not in create_app(Settings()).openapi()["paths"]
    for kw in (
        {"api_imports_enabled": False},
        {"api_search_enabled": False},
        {"web_dist": None},
        {"web_dist": Path("relative")},
        {"web_dist": Path("/a/../b")},
    ):
        with pytest.raises(ValidationError):
            config(Path("/unused"), **kw)


def test_catalogue_owner_strict_body_query_and_static_errors(client):
    c, repo = client
    c.headers["Authorization"] = "Bearer " + TOKEN
    repo.topics.return_value = {"topics": [], "next_after": None}
    assert c.get("/v1/topics?after=topic-a").status_code == 200
    repo.topics.assert_called_once_with("local", "topic-a")
    for query in ("?after=a&after=b", "?owner=x", "?after=", "?after=%FF", "?after=a%0A"):
        assert c.get("/v1/topics" + query).status_code == 400
    assert c.request("GET", "/v1/topics", content=b"x").status_code == 400
    repo.create_topic.return_value = {
        "topic": {"topic_id": "t", "name": "é主题", "source_count": 0, "indexed": False}
    }
    assert c.post("/v1/topics", json={"topic_id": "t", "name": " e\u0301主题 "}).status_code == 200
    repo.create_topic.assert_called_with("local", "t", "é主题")
    assert (
        c.post("/v1/topics", json={"topic_id": "t", "name": "a", "owner": "other"}).status_code
        == 422
    )
    assert (
        c.post(
            "/v1/topics",
            content='{"name":"a","name":"b"}',
            headers={"Content-Type": "application/json"},
        ).status_code
        == 400
    )
    repo.create_topic.side_effect = WorkspaceError("topic_conflict")
    assert c.post("/v1/topics", json={"topic_id": "t", "name": "x"}).status_code == 409
    repo.create_topic.side_effect = QueueError("private DSN")
    assert c.post("/v1/topics", json={"topic_id": "t", "name": "x"}).json() == {
        "error": {"code": "storage_outcome_unknown"}
    }
    repo.sources.side_effect = WorkspaceError("not_found")
    assert c.get("/v1/topics/t/sources").status_code == 404
    repo.jobs.return_value = {"jobs": [], "has_more": False, "payload": "private"}
    r = c.get("/v1/topics/t/jobs")
    assert r.status_code == 500 and "private" not in r.text


@pytest.mark.parametrize("value", [None, "", "  ", "a\0b", "a\nb", "a\u202eb", "a" * 81, "\ud800"])
def test_name_rejects_ambiguous_or_unbounded_values(value):
    with pytest.raises(ValueError):
        topic_name(value)
