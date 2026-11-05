"""DEV028 independent offline probes; no PG, network, signals, or application startup."""

import ast
import builtins
import html
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def launcher(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("forbidden process/network/signal operation")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "bind", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    for name in ("execv", "execve", "execvp", "execvpe", "system", "kill", "killpg"):
        monkeypatch.setattr(os, name, forbidden)
    spec = importlib.util.spec_from_file_location("reviewer_trial", ROOT / "scripts/try_mvp.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(path, resource="assets/main.js"):
    path.mkdir(parents=True, exist_ok=True)
    target = path / resource
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("// synthetic")
    (path / "index.html").write_text(
        '<html><head><script src="/app/' + resource + '"></script></head><body></body></html>'
    )
    return path


def prepare_web_function():
    # Compile the exact existing pure function, without importing vka_core or services.
    tree = ast.parse((ROOT / "scripts/trial_support.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "prepare_web")
    namespace = {"Path": Path, "html": html, "shutil": shutil, "PAGES": {}}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "trial_support.py:prepare_web", "exec"), namespace)
    return namespace["prepare_web"]


def route_asset_pattern():
    tree = ast.parse((ROOT / "apps/api/vka_api/web_routes.py").read_text())
    node = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "_ASSET" for t in n.targets))
    return re.compile(ast.literal_eval(node.value.args[0]))


@pytest.mark.parametrize("asset", ["main.js", "assets/main.min.js", "assets/nested/main.js"])
def test_reject_resource_that_existing_api_cannot_serve(launcher, tmp_path, asset):
    web = build(tmp_path / "web", asset)
    assert route_asset_pattern().fullmatch(asset) is None
    assert launcher.web_ready(web) is False


@pytest.mark.parametrize("case", ["internal_symlink", "missing_body", "too_many_files"])
def test_reject_build_that_trial_prepare_web_rejects(launcher, tmp_path, case):
    web = build(tmp_path / "web")
    if case == "internal_symlink":
        asset = web / "assets/main.js"
        asset.rename(web / "assets/actual.js")
        asset.symlink_to("actual.js")
    elif case == "missing_body":
        index = web / "index.html"
        index.write_text(index.read_text().replace("<body>", "<body class='app'>"))
    else:
        for number in range(511):
            (web / f"extra-{number}").write_text("")
    with pytest.raises(ValueError):
        prepare_web_function()(web, tmp_path / "prepared")
    assert launcher.web_ready(web) is False


def test_symlink_loop_returns_static_failed_check(launcher, monkeypatch, tmp_path, capsys):
    web = build(tmp_path / "PRIVATE_SYNTHETIC_PATH")
    asset = web / "assets/main.js"
    asset.unlink()
    asset.symlink_to("main.js")
    monkeypatch.setattr(launcher, "postgres_ready", lambda: True)
    assert launcher.main(["--check", "--json", "--web-dist", str(web)]) == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["ready"] is False
    assert "PRIVATE_SYNTHETIC_PATH" not in captured.out + captured.err


def test_malformed_lock_row_returns_false(launcher, tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies=["demo==1.0"]\n')
    (tmp_path / "uv.lock").write_text('[[package]]\nname=123\nversion="1.0"\n')
    assert launcher.dependencies_ready(tmp_path) is False


def test_only_direct_dependencies_not_dev_or_embedding(launcher, monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\ndependencies=["demo[extra]>=1"]\n'
        '[dependency-groups]\ndev=["pytest==1"]\nembedding=["onnxruntime==1"]\n'
    )
    (tmp_path / "uv.lock").write_text('[[package]]\nname="demo"\nversion="1.0"\n')
    seen = []
    monkeypatch.setattr(launcher.importlib.metadata, "version", lambda name: seen.append(name) or "1.0")
    assert launcher.dependencies_ready(tmp_path)
    assert seen == ["demo"]


def test_foreign_package_origin_rejected(launcher, monkeypatch, tmp_path):
    from types import SimpleNamespace
    monkeypatch.setattr(launcher.importlib.util, "find_spec", lambda name: SimpleNamespace(origin=str(tmp_path / "foreign.py")))
    assert launcher.local_packages_ready(ROOT) is False


def test_real_preflight_stub_pg_no_config_read_or_service(launcher, monkeypatch, tmp_path, capsys):
    web = build(tmp_path / "web")
    pg = tmp_path / "pg"
    pg.mkdir()
    for name in ("postgres", "pg_ctl", "initdb", "pg_config"):
        tool = pg / name
        tool.write_text("must never execute")
        tool.chmod(0o700)
    share = tmp_path / "share"
    (share / "extension").mkdir(parents=True)
    (share / "extension/vector.control").write_text("synthetic")
    monkeypatch.setattr(launcher, "PG_BIN", pg)
    calls = []

    def read_version(argv, **kwargs):
        calls.append([str(x) for x in argv])
        assert kwargs == {"text": True, "stderr": subprocess.DEVNULL, "timeout": 5}
        if argv == [pg / "postgres", "--version"]:
            return "postgres (PostgreSQL) 17.7\n"
        assert argv == [pg / "pg_config", "--sharedir"]
        return str(share) + "\n"

    monkeypatch.setattr(subprocess, "check_output", read_version)
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        assert not name.startswith(("vka_", "dotenv", "agents", "openai"))
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    reads = []
    for owner in (builtins, io):
        original = owner.open

        def guarded_open(file, mode="r", *args, _original=original, **kwargs):
            if isinstance(file, (str, os.PathLike)):
                path = Path(file)
                assert path.name != ".env" and "secret" not in path.name.lower()
                assert not any(flag in mode for flag in "wax+")
                reads.append(str(path))
            return _original(file, mode, *args, **kwargs)

        monkeypatch.setattr(owner, "open", guarded_open)
    assert launcher.main(["--check", "--json", "--web-dist", str(web)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ready"] and result["mode"] == "synthetic_ephemeral"
    assert len(calls) == 2
    assert len(reads) >= 3


@pytest.mark.parametrize("argv", [
    ["--root", "/synthetic/persistent"], ["--database-url", "synthetic"],
    ["--removals"], ["--supplements"], ["--trial"], ["--che"],
])
def test_persistent_fixture_and_abbreviated_options_rejected(launcher, monkeypatch, argv):
    monkeypatch.setattr(launcher, "preflight", lambda *args: pytest.fail("reached preflight"))
    with pytest.raises(SystemExit) as raised:
        launcher.main(argv)
    assert raised.value.code == 2


def test_exec_error_is_static(launcher, monkeypatch, capsys):
    monkeypatch.setattr(launcher, "preflight", lambda *args: {"ready": True, "checks": []})

    def fail(*args):
        raise OSError("PRIVATE_SYNTHETIC_EXEC_MARKER")

    monkeypatch.setattr(os, "execv", fail)
    assert launcher.main([]) == 2
    captured = capsys.readouterr()
    assert "PRIVATE_SYNTHETIC_EXEC_MARKER" not in captured.out + captured.err
    assert "进程未能启动" in captured.err


def test_shell_space_chinese_and_literal_argument_forwarding(tmp_path):
    # Only this probe creates a child: /bin/sh executes a print-only shell stub.
    root = tmp_path / "中文 项目 $(literal)"
    (root / ".venv/bin").mkdir(parents=True)
    launcher = root / "启动模拟试用.command"
    launcher.write_bytes((ROOT / "启动模拟试用.command").read_bytes())
    stub = root / ".venv/bin/python"
    stub.write_text("#!/bin/sh\nprintf '%s\\0' \"$@\"\n")
    stub.chmod(0o700)
    args = ["--check", "--web-dist", str(tmp_path / "中文 web $(literal);*"), ""]
    result = subprocess.run(["/bin/sh", str(launcher), *args], cwd=tmp_path, capture_output=True)
    assert result.returncode == 0 and result.stderr == b""
    assert result.stdout.decode().split("\0") == ["-I", str(root / "scripts/try_mvp.py"), *args, ""]


def test_shell_missing_python_static_failure(tmp_path):
    root = tmp_path / "中文 空 环境"
    root.mkdir()
    launcher = root / "启动模拟试用.command"
    launcher.write_bytes((ROOT / "启动模拟试用.command").read_bytes())
    result = subprocess.run(["/bin/sh", str(launcher), "--check"], cwd=tmp_path, capture_output=True)
    assert result.returncode == 2 and result.stdout == b""
    assert "不会自动安装" in result.stderr.decode()
