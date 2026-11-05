"""Offline contract checks for the retained synthetic trial entry points."""

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def launcher(monkeypatch):
    module = load("persistent_launcher", ROOT / "scripts/try_mvp.py")
    monkeypatch.setattr(
        module, "preflight", lambda *_: {"ready": True, "mode": module.MODE, "checks": []}
    )
    return module


def test_check_is_read_only_and_reports_mode(launcher, monkeypatch, tmp_path, capsys):
    workspace = tmp_path / "missing" / "workspace"
    monkeypatch.setattr(launcher.os, "execv", lambda *_: pytest.fail("unexpected process"))
    assert (
        launcher.main(["--check", "--json", "--workspace", str(workspace), "--create-workspace"])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["mode"] == "synthetic_persistent"
    assert not workspace.parent.exists()
    assert launcher.main(["--check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["mode"] == "synthetic_ephemeral"


@pytest.mark.parametrize("arguments", [["--create-workspace"], ["--workspace", "relative"]])
def test_reject_invalid_arguments_before_preflight(launcher, monkeypatch, arguments):
    monkeypatch.setattr(launcher, "preflight", lambda *_: pytest.fail("unexpected preflight"))
    with pytest.raises(SystemExit) as error:
        launcher.main(arguments)
    assert error.value.code == 2


@pytest.mark.parametrize(
    "extra",
    [[], ["--workspace", "/tmp/example"], ["--workspace", "/tmp/example", "--create-workspace"]],
)
def test_exec_preserves_temporary_argv_and_forwards_flags(launcher, monkeypatch, extra, capsys):
    calls = []
    monkeypatch.setattr(
        launcher.os, "execv", lambda executable, argv: calls.append((executable, argv))
    )
    assert launcher.main(extra) == 0
    assert calls == [
        (
            launcher.sys.executable,
            [
                launcher.sys.executable,
                "-I",
                str(ROOT / "scripts/chat_fixture.py"),
                "--trial",
                "--web-dist",
                str(ROOT / "apps/client/dist"),
                *extra,
            ],
        )
    ]
    output = capsys.readouterr().out
    assert ("数据保留" if extra else "数据删除") in output


def test_banners_keep_temporary_default_and_explain_persistence(tmp_path):
    trial = load("persistent_trial_support", ROOT / "scripts/trial_support.py")
    source = tmp_path / "source"
    source.mkdir()
    (source / "index.html").write_text("<html><head></head><body></body></html>", encoding="utf-8")
    for persistent in (False, True):
        result = trial.prepare_web(source, tmp_path / str(persistent), persistent=persistent)
        content = (result / "index.html").read_text(encoding="utf-8")
        if persistent:
            assert all(
                text in content
                for text in (
                    "模拟模式 · 本机保留",
                    "合成资料",
                    "stop",
                    "数据保留",
                    "删除主题不等于删除整个工作区",
                )
            )
        else:
            assert "模拟模式 · 临时数据" in content
            assert "退出演示后本次资料与会话会删除" in content


def test_wrapper_default_existing_link_and_explicit_args(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".venv/bin").mkdir(parents=True)
    wrapper = repo / "打开保留模拟试用.command"
    shutil.copy(ROOT / wrapper.name, wrapper)
    python = repo / ".venv/bin/python"
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {**os.environ, "HOME": str(home)}
    workspace = home / "Library/Application Support/VKA-Synthetic"

    def run(*args):
        return subprocess.run(
            [str(wrapper), *args], env=env, text=True, capture_output=True, check=True
        ).stdout.splitlines()[2:]

    assert run() == ["--workspace", str(workspace), "--create-workspace"]
    assert not workspace.parent.exists()
    workspace.parent.mkdir(parents=True)
    workspace.mkdir()
    assert run() == ["--workspace", str(workspace)]
    workspace.rmdir()
    workspace.symlink_to(home / "missing")
    assert run() == ["--workspace", str(workspace)]
    assert run("--check", "--workspace", "/a path") == ["--check", "--workspace", "/a path"]
