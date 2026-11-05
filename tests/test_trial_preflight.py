"""Read-only prerequisite checks for the existing mounted trial build."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "trial_preflight", Path(__file__).resolve().parents[1] / "scripts/try_mvp.py"
)
trial = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(trial)


@pytest.mark.parametrize("url", ["/app/assets/main.js", "assets/main.js"])
def test_build_mount_and_relative_assets(tmp_path, url):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/main.js").write_text("// synthetic fixture")
    (tmp_path / "index.html").write_text(
        f'<html><head><script src="{url}"></script></head><body></body></html>'
    )
    assert trial.web_ready(tmp_path)


@pytest.mark.parametrize(
    "url",
    [
        "/app/missing.js",
        "https://example.org/main.js",
        "//example.org/main.js",
        "/elsewhere/main.js",
        "../outside.js",
    ],
)
def test_missing_remote_or_outside_resources_rejected(tmp_path, url):
    (tmp_path / "index.html").write_text(
        f'<html><head><script src="{url}"></script></head><body></body></html>'
    )
    assert not trial.web_ready(tmp_path)


def test_resource_link_cannot_escape_build(tmp_path):
    build = tmp_path / "web"
    build.mkdir()
    (tmp_path / "outside.js").write_text("// synthetic fixture")
    (build / "main.js").symlink_to(tmp_path / "outside.js")
    (build / "index.html").write_text(
        '<html><head><script src="/app/main.js"></script></head><body></body></html>'
    )
    assert not trial.web_ready(build)


def test_missing_pg_tools_never_runs_subprocess(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "PG_BIN", tmp_path)
    monkeypatch.setattr(
        trial.subprocess, "check_output", lambda *a, **k: pytest.fail("must not run")
    )
    assert not trial.postgres_ready()


def test_dependency_mismatch_without_installation(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = ["demo==1.0"]\n')
    (tmp_path / "uv.lock").write_text('[[package]]\nname = "demo"\nversion = "1.0"\n')
    monkeypatch.setattr(trial.importlib.metadata, "version", lambda name: "0.9")
    assert not trial.dependencies_ready(tmp_path)


def test_version_read_failure_is_static_false(tmp_path, monkeypatch):
    monkeypatch.setattr(trial.os, "access", lambda *a: True)

    def fail(*args, **kwargs):
        raise OSError("PRIVATE_CONFIGURATION_MARKER")

    monkeypatch.setattr(trial.subprocess, "check_output", fail)
    assert not trial.postgres_ready()
