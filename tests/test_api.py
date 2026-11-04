import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core.config import Settings


def test_health_distinguishes_foundation_from_product():
    app = create_app(Settings())
    with TestClient(app) as client:
        assert client.get("/health/live").json() == {"status": "alive", "service": "api"}
        response = client.get("/health/ready")
        assert response.status_code == 200
        payload = response.json()
        assert payload["scope"] == "offline_foundation"
        assert payload["product_ready"] is False
        assert set(payload["dependencies"].values()) == {"not_configured"}
    assert app.state.started is False


def test_ready_is_503_without_startup():
    client = TestClient(create_app(Settings()))
    assert client.get("/health/ready").status_code == 503


def test_api_cli_rejects_config_without_leaking_value(monkeypatch):
    sentinel = "private-secret-value"
    monkeypatch.setenv("VKA_API_PORT", sentinel)
    result = subprocess.run(
        [sys.executable, "-m", "vka_api.main"], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 2
    assert "Invalid configuration" in result.stderr
    assert sentinel not in result.stderr + result.stdout


def test_app_factories_are_isolated():
    first = create_app(Settings(api_port=8001))
    second = create_app(Settings(api_port=8002))
    with TestClient(first):
        assert first.state.started is True
        assert second.state.started is False
        assert first.state.settings.api_port == 8001


@pytest.mark.parametrize("module", ["vka_api.main", "vka_worker.main"])
def test_cli_rejects_malformed_dotenv(module, tmp_path):
    sentinel = "private-unclosed"
    (tmp_path / ".env").write_text(f'VKA_API_PORT="{sentinel}\n', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", module], capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 2
    assert sentinel not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_worker_cli_rejects_busy_loop_interval(monkeypatch):
    monkeypatch.setenv("VKA_WORKER_POLL_INTERVAL_SECONDS", "1e-300")
    result = subprocess.run(
        [sys.executable, "-m", "vka_worker.main", "--once"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 2
