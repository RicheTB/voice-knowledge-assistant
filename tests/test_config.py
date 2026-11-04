import pytest
from pydantic import ValidationError
from vka_core.config import load_settings


def test_defaults_are_offline_and_loopback():
    settings = load_settings()
    assert settings.api_host == "127.0.0.1"
    assert settings.app_env == "local"


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("VKA_API_PORT=8010\nVKA_APP_ENV=test\n", encoding="utf-8")
    monkeypatch.setenv("VKA_API_PORT", "8020")
    settings = load_settings(env)
    assert settings.api_port == 8020
    assert settings.app_env == "test"


@pytest.mark.parametrize(
    "key,value",
    [
        ("VKA_API_PORT", "0"),
        ("VKA_API_PORT", "65536"),
        ("VKA_API_PORT", "bad"),
        ("VKA_API_HOST", "0.0.0.0"),
        ("VKA_APP_ENV", "production"),
        ("VKA_LOG_LEVEL", "TRACE"),
        ("VKA_WORKER_POLL_INTERVAL_SECONDS", "0"),
        ("VKA_WORKER_POLL_INTERVAL_SECONDS", "-1"),
        ("VKA_WORKER_POLL_INTERVAL_SECONDS", "nan"),
        ("VKA_WORKER_POLL_INTERVAL_SECONDS", "inf"),
        ("VKA_WORKER_POLL_INTERVAL_SECONDS", "61"),
    ],
)
def test_invalid_config_is_rejected(monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        load_settings(None)


def test_explicitly_disable_dotenv(tmp_path):
    (tmp_path / ".env").write_text("VKA_API_PORT=broken\n", encoding="utf-8")
    assert load_settings(None).api_port == 8000


def test_unknown_dotenv_setting_catches_typos(tmp_path):
    (tmp_path / ".env").write_text("VKA_API_POTR=9000\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_settings()


@pytest.mark.parametrize("interval", ["1e-300", "0.099"])
def test_poll_interval_has_practical_minimum(monkeypatch, interval):
    monkeypatch.setenv("VKA_WORKER_POLL_INTERVAL_SECONDS", interval)
    with pytest.raises(ValidationError):
        load_settings(None)


@pytest.mark.parametrize("interval", ["0.1", "60"])
def test_poll_interval_accepts_boundaries(monkeypatch, interval):
    monkeypatch.setenv("VKA_WORKER_POLL_INTERVAL_SECONDS", interval)
    assert load_settings(None).worker_poll_interval_seconds == float(interval)


def test_malformed_dotenv_does_not_fall_back_to_defaults(tmp_path, capsys):
    (tmp_path / ".env").write_text('VKA_API_PORT="private-unclosed\n', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid dotenv syntax"):
        load_settings()
    assert "private-unclosed" not in str(capsys.readouterr())


@pytest.mark.parametrize(
    "missing", ["database_url", "api_token", "search_model_root", "search_assets"]
)
def test_search_requires_explicit_local_configuration(missing):
    from vka_core.config import Settings

    values = dict(
        api_search_enabled=True,
        database_url="host=unused user=unused dbname=unused",
        api_token="t" * 32,
        search_model_root="/model",
        search_assets="/assets.json",
    )
    del values[missing]
    with pytest.raises(ValidationError):
        Settings(**values)


@pytest.mark.parametrize("key", ["search_model_root", "search_assets"])
def test_search_rejects_relative_paths_without_probing_files(key):
    from vka_core.config import Settings

    values = dict(
        api_search_enabled=True,
        database_url="host=unused user=unused dbname=unused",
        api_token="t" * 32,
        search_model_root="/nonexistent/model",
        search_assets="/nonexistent/assets.json",
    )
    assert Settings(**values).api_search_enabled
    values[key] = "relative/path"
    with pytest.raises(ValidationError):
        Settings(**values)
