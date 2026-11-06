"""Offline boundaries for the explicit synthetic user trial, never a PG probe."""

import importlib.util
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "trial_support", Path(__file__).parents[1] / "scripts" / "trial_support.py"
)
trial = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(trial)


@pytest.mark.parametrize("failure_at", ["payload", "publish"])
def test_cancelled_claim_does_not_stop_next_independent_job(failure_at):
    current = {"id": 0}
    published = []

    def claim(_):
        current["id"] += 1
        return {"id": current["id"], "lease_token": "lease"}

    def payload(task, lease):
        if task == 1 and failure_at == "payload":
            raise trial.ImportJobError("lease_lost")
        return {"documents": [{"chunks": ["synthetic"]}]}

    def publish(task, lease, vectors, stop):
        if task == 1 and failure_at == "publish":
            raise trial.ImportJobError("lease_lost")
        published.append(task)

    workspace = SimpleNamespace(claim_import=claim, payload=payload, publish=publish)
    stop = threading.Event()
    trial.index_one(workspace, stop)
    trial.index_one(workspace, stop)
    assert published == [2] and not stop.is_set()


def test_uncertain_database_error_is_not_silently_retried():
    def payload(*args):
        raise trial.ImportJobError("database_unavailable")

    workspace = SimpleNamespace(
        claim_import=lambda _: {"id": 1, "lease_token": "lease"}, payload=payload
    )
    with pytest.raises(trial.ImportJobError, match="database_unavailable"):
        trial.index_one(workspace, threading.Event())


def test_trial_does_not_inherit_environment_or_dotenv(monkeypatch, tmp_path):
    monkeypatch.setenv("VKA_TEXT_API_KEY", "sentinel-only-never-a-key")
    monkeypatch.setenv("VKA_SEARCH_CACHE_ENABLED", "true")
    monkeypatch.setenv("VKA_DATABASE_URL", "not-a-trial-database")
    envfile = tmp_path / ".env"
    envfile.write_text("VKA_TEXT_API_KEY=dotenv-sentinel\n")
    settings = trial.TrialSettings(_env_file=envfile)
    assert settings.text_api_key is None
    assert settings.database_url is None
    assert settings.search_cache_enabled is False


@pytest.mark.parametrize("text", ["火星仅是合成地名。", " " * 300 + "有效正文", "证据" * 200])
def test_excerpt_is_bounded_current_evidence_not_canned_answer(text):
    answer = trial.answer({"evidence": [{"chunk_id": "current", "text": text}]})
    quote = answer["citations"][0]["quote"]
    assert 2 <= len(quote) <= 240 and quote in text
    assert answer["citations"][0]["chunk_id"] == "current"
    assert answer["answer"].startswith("【模拟摘录：仅验证流程，未作语义判断】")
    assert "PostgreSQL" not in answer["answer"]


def test_no_evidence_refuses_and_does_not_use_question_or_history():
    answer = trial.answer({"question": "伪造事实", "history": ["伪造引用"], "evidence": []})
    assert answer["status"] == "insufficient_evidence"
    assert not answer["citations"] and "伪造" not in answer["answer"]


@pytest.mark.parametrize(
    "url,hosts",
    [
        ("https://example.org/unknown", ["example.org"]),
        ("https://example.org/hours?extra=1", ["example.org"]),
        ("https://example.org/hours", ["example.org", "other.example"]),
        ("http://example.org/hours", ["example.org"]),
    ],
)
def test_unlisted_fetch_rejects_before_lease_or_admission(url, hosts):
    def forbidden(*_):
        pytest.fail("unlisted source must not reach admission")

    with pytest.raises(trial.FetchProcessError, match="fetch_failed"):
        trial.fetch(
            url,
            allowed_hosts=hosts,
            on_attempt=forbidden,
            heartbeat=forbidden,
            stop=threading.Event(),
            wall_seconds=10,
        )


def test_fetch_obeys_stop_lease_and_attempt_before_returning_fixed_bytes():
    attempted = []
    options = dict(
        allowed_hosts=["example.org"],
        on_attempt=lambda url: attempted.append(url) or True,
        heartbeat=lambda: True,
        stop=threading.Event(),
        wall_seconds=10,
    )
    url = "https://example.org/hours"
    options["stop"].set()
    with pytest.raises(trial.FetchProcessError, match="stopped"):
        trial.fetch(url, **options)
    assert not attempted
    options["stop"].clear()
    with pytest.raises(trial.FetchProcessError, match="lease_lost"):
        trial.fetch(url, **{**options, "heartbeat": lambda: False})
    assert not attempted
    with pytest.raises(trial.FetchProcessError, match="lease_lost"):
        trial.fetch(url, **{**options, "on_attempt": lambda _: False})
    result = trial.fetch(url, **options)
    assert attempted == [url]
    assert result["raw"].decode() == trial.PAGES[url]
    assert result["resolved_uri"] == url


def build(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "index.html").write_text(
        '<html><head></head><body><div id="root"></div></body></html>'
    )
    (source / "assets").mkdir()
    (source / "assets" / "app.js").write_text("// original app")
    return source


def test_banner_is_copy_only_and_compatible_with_self_only_csp(tmp_path):
    source = build(tmp_path)
    original = (source / "index.html").read_bytes()
    dest = trial.prepare_web(source, tmp_path / "copy")
    html = (dest / "index.html").read_text()
    assert (source / "index.html").read_bytes() == original
    assert not (source / "assets" / "vka-trial-mode.css").exists()
    assert html.index("模拟模式 · 临时数据") < html.index('<div id="root">')
    assert 'data-vka-discovery="trial_catalog_v1"' in html
    assert b"data-vka-discovery" not in original
    assert "退出演示后本次资料与会话会删除" in html
    assert '<link rel="stylesheet" href="/app/assets/vka-trial-mode.css">' in html
    assert "<style" not in html and "style=" not in html
    assert (dest / "assets" / "vka-trial-mode.css").is_file()


def test_linked_build_and_existing_destination_are_rejected(tmp_path):
    source = build(tmp_path)
    destination = tmp_path / "copy"
    destination.mkdir()
    with pytest.raises(ValueError, match="new trial"):
        trial.prepare_web(source, destination)
    (source / "assets" / "link").symlink_to(source / "index.html")
    with pytest.raises(ValueError, match="links"):
        trial.prepare_web(source, tmp_path / "different")
    assert not (tmp_path / "different").exists()


def test_css_name_collision_never_modifies_original(tmp_path):
    source = build(tmp_path)
    existing = source / "assets" / "vka-trial-mode.css"
    existing.write_text("original")
    with pytest.raises(FileExistsError):
        trial.prepare_web(source, tmp_path / "copy")
    assert existing.read_text() == "original"


@pytest.fixture
def discovery_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from vka_api.local_http import LocalHTTP

    app = FastAPI()
    trial.register_discovery(app)
    config = SimpleNamespace(
        api_host="127.0.0.1", api_port=8000, api_token=SecretStr("trial-token")
    )
    with TestClient(
        LocalHTTP(app, config=config),
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer trial-token"},
    ) as client:
        yield client


def test_preview_matches_fetchable_pages_and_limits_query_data(discovery_client):
    path = "/v1/trial/discovery-preview"
    all_pages = discovery_client.post(path, json={"query": "青岚资料室"})
    assert all_pages.status_code == 200
    assert all_pages.headers["cache-control"] == "no-store"
    assert all_pages.json()["provider"] == "trial_catalog_v1"
    assert {item["url"]: item["excerpt"] for item in all_pages.json()["candidates"]} == trial.PAGES
    found = discovery_client.post(path, json={"query": "  复印 免费  "}).json()
    assert found["query"] == "复印 免费"
    assert [item["source_id"] for item in found["candidates"]] == ["trial-fees"]
    assert discovery_client.post(path, json={"query": "木星"}).json()["candidates"] == []
    assert (
        discovery_client.post(
            path, json={"query": "费用"}, headers={"Authorization": ""}
        ).status_code
        == 401
    )
    assert discovery_client.post(path + "?q=hidden", json={"query": "费用"}).status_code == 400


@pytest.mark.parametrize(
    "payload,code",
    [
        (b'{"query":"a","query":"b"}', 400),
        (b'{"query":"a","memory":"secret"}', 422),
        (b'{"query":null}', 422),
        (b'{"query":"  "}', 422),
        (b'{"query":"x\\ny"}', 422),
        (b'{"query":"' + b"a" * 121 + b'"}', 422),
        (b"x" * 2049, 413),
    ],
)
def test_preview_rejects_invalid_queries_without_reflecting_input(discovery_client, payload, code):
    response = discovery_client.post(
        "/v1/trial/discovery-preview", content=payload, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == code
    assert set(response.json()) == {"error"}


def test_discovery_route_requires_explicit_trial_wiring():
    from vka_api.main import create_app

    app = create_app(trial.TrialSettings(_env_file=None))
    assert "/v1/trial/discovery-preview" not in {route.path for route in app.routes}
