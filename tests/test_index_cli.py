"""Offline CLI boundaries: count calls instead of swallowing sentinel exceptions."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, call

import psycopg
import pytest
from vka_core import index_cli as cli
from vka_core import vector_cli
from vka_core.config import load_settings

GENERATION = "11111111-1111-4111-8111-111111111111"
TOKEN = "22222222-2222-4222-8222-222222222222"
CHUNK = "a" * 64
SECRET = "postgresql://secret-user:secret-password@private-host/private-db"
VECTOR = [1.0] + [0.0] * 1023
CASES = [
    ("status", [], "status", ()),
    (
        "activate",
        ["--generation-id", GENERATION, "--profile-id", "p", "--expected-index-revision", "0"],
        "activate",
        (GENERATION, "p", 0),
    ),
    ("acquire", ["--profile-id", "p"], "acquire", ("p", 30)),
    ("renew", ["--lease-token", TOKEN], "renew", (TOKEN, 30)),
    ("release", ["--lease-token", TOKEN], "release", (TOKEN,)),
    (
        "search",
        ["--lease-token", TOKEN, "--profile-id", "p", "--vector-file", "query.json"],
        "search_leased",
        (TOKEN, "p", VECTOR, 5),
    ),
    (
        "resolve",
        ["--lease-token", TOKEN, "--profile-id", "p", "--chunk-ids", CHUNK],
        "resolve_leased",
        (TOKEN, "p", [CHUNK]),
    ),
]
MUTATIONS = {"activate", "acquire", "renew", "release"}


@pytest.fixture(autouse=True)
def forbidden_side_effects(monkeypatch):
    database, network, inference = Mock(), Mock(), Mock()
    monkeypatch.setattr(psycopg, "connect", database)
    monkeypatch.setattr(socket.socket, "connect", network)
    monkeypatch.setattr(vector_cli, "encode_corpus", inference)
    yield
    # A caught exception from any sentinel still fails these explicit call checks.
    database.assert_not_called()
    network.assert_not_called()
    inference.assert_not_called()


def arguments(case, output="receipt.json"):
    return [case[0], "--owner-id", "o", "--scope-id", "s", "--output", str(output), *case[1]]


@pytest.fixture
def boundary(monkeypatch):
    Path("query.json").write_text(json.dumps(VECTOR))
    repo = Mock()
    for _, _, method, _ in CASES:
        getattr(repo, method).return_value = {"result": method}
    repo.release.return_value = False
    factory = Mock(return_value=repo)
    settings = Mock(
        return_value=SimpleNamespace(database_url=SimpleNamespace(get_secret_value=lambda: SECRET))
    )
    reader = Mock(wraps=cli.read_json)
    writer = Mock(wraps=cli.write_new)
    monkeypatch.setattr(cli, "_repository", factory)
    monkeypatch.setattr(cli, "load_settings", settings)
    monkeypatch.setattr(cli, "read_json", reader)
    monkeypatch.setattr(cli, "write_new", writer)
    return SimpleNamespace(
        repo=repo, factory=factory, settings=settings, reader=reader, writer=writer
    )


def assert_untouched(boundary):
    boundary.settings.assert_not_called()
    boundary.factory.assert_not_called()
    boundary.reader.assert_not_called()
    boundary.writer.assert_not_called()
    assert boundary.repo.mock_calls == []


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_dispatch_and_receipt(case, boundary, capsys):
    assert cli.main(arguments(case)) == 0
    method = case[2]
    assert boundary.repo.mock_calls == [call.__getattr__(method)("o", "s", *case[3])]
    boundary.factory.assert_called_once_with(SECRET)
    boundary.settings.assert_called_once_with()
    boundary.writer.assert_called_once()
    expected = {"released": False} if method == "release" else {"result": method}
    assert json.loads(Path("receipt.json").read_text()) == expected
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_lazy_factory_uses_index_repository(monkeypatch):
    module = ModuleType("vka_core.index_lifecycle")
    module.IndexRepository = Mock()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    assert cli._repository(SECRET) is module.IndexRepository.return_value
    module.IndexRepository.assert_called_once_with(SECRET)


def test_real_repository_constructor_is_offline():
    from vka_core.index_lifecycle import IndexRepository

    assert isinstance(cli._repository(SECRET), IndexRepository)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_no_default_database(case, boundary, capsys):
    boundary.settings.return_value = SimpleNamespace(database_url=None)
    assert cli.main(arguments(case)) == 2
    boundary.factory.assert_not_called()
    boundary.writer.assert_not_called()
    assert boundary.repo.mock_calls == []
    assert not Path("receipt.json").exists()
    assert "Traceback" not in capsys.readouterr().err


def test_real_settings_have_no_default_database(boundary, monkeypatch):
    monkeypatch.setattr(cli, "load_settings", load_settings)
    assert cli.main(arguments(CASES[0])) == 2
    boundary.factory.assert_not_called()
    boundary.writer.assert_not_called()
    assert boundary.repo.mock_calls == []


@pytest.mark.parametrize(
    "content",
    [
        "unclosed='" + SECRET,
        "VKA_UNKNOWN_SETTING=" + SECRET,
        "VKA_API_PORT=" + SECRET,
    ],
)
def test_real_configuration_failures_do_not_leak(content, boundary, monkeypatch, capsys):
    Path(".env").write_text(content)
    monkeypatch.setattr(cli, "load_settings", load_settings)
    assert cli.main(arguments(CASES[0])) == 2
    boundary.factory.assert_not_called()
    boundary.writer.assert_not_called()
    assert boundary.repo.mock_calls == []
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert "Traceback" not in captured.err


def test_module_entrypoint_without_database_is_offline(tmp_path):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("VKA_")}
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "vka_core.index_cli",
            *arguments(CASES[0]),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert run.returncode == 2
    assert "operation failed" in run.stderr and "Traceback" not in run.stderr
    assert not (tmp_path / "receipt.json").exists()


def required_arguments():
    for case in CASES:
        argv = arguments(case)
        for position, value in enumerate(argv):
            if value.startswith("--"):
                yield case[0] + ":" + value, argv[:position] + argv[position + 2 :]


@pytest.mark.parametrize("name,argv", list(required_arguments()))
def test_missing_required_arguments_do_not_touch_dependencies(name, argv, boundary, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 2
    assert_untouched(boundary)
    assert "invalid arguments" in capsys.readouterr().err


@pytest.mark.parametrize(
    "case,flag,value",
    [
        (CASES[1], "--expected-index-revision", "-1"),
        (CASES[1], "--expected-index-revision", "true"),
        (CASES[1], "--expected-index-revision", "1.0"),
        (CASES[1], "--generation-id", SECRET),
        (CASES[2], "--ttl-seconds", "0"),
        (CASES[2], "--ttl-seconds", "61"),
        (CASES[3], "--ttl-seconds", "-1"),
        (CASES[3], "--ttl-seconds", "1.5"),
        (CASES[3], "--ttl-seconds", "True"),
        (CASES[4], "--lease-token", SECRET),
        (CASES[5], "--k", "0"),
        (CASES[5], "--k", "51"),
        (CASES[5], "--k", "false"),
        (CASES[6], "--chunk-ids", SECRET),
        (CASES[0], "--owner-id", " "),
        (CASES[0], "--scope-id", "x" * 513),
        (CASES[2], "--profile-id", ""),
    ],
)
def test_invalid_values_fail_before_side_effects(case, flag, value, boundary, capsys):
    argv = arguments(case)
    if flag in argv:
        argv[argv.index(flag) + 1] = value
    else:
        argv.extend([flag, value])
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 2
    assert_untouched(boundary)
    error = capsys.readouterr().err
    assert SECRET not in error and "private-host" not in error and "Traceback" not in error


@pytest.mark.parametrize("argv", [[], ["migrate"], ["encode-eval"], ["status", "--owner", "o"]])
def test_only_exact_explicit_commands_and_options(argv, boundary):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(argv)
    assert exit_info.value.code == 2
    assert_untouched(boundary)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
@pytest.mark.parametrize("kind", ["file", "directory", "symlink", "dangling-symlink"])
def test_existing_output_prevents_all_dependency_calls(case, kind, boundary):
    output = Path("receipt.json")
    if kind == "file":
        output.write_text("keep")
    elif kind == "directory":
        output.mkdir()
    else:
        output.symlink_to("query.json" if kind == "symlink" else "missing-target")
    assert cli.main(arguments(case)) == 2
    assert_untouched(boundary)
    if kind == "file":
        assert output.read_text() == "keep"
    elif kind.endswith("symlink"):
        assert output.is_symlink()
    else:
        assert output.is_dir()


@pytest.mark.parametrize(
    "payload",
    [
        "not-json " + SECRET,
        '{"private": 1, "private": 2}',
        json.dumps([1.0]),
        json.dumps([0.0] * 1024),
        json.dumps([True] + [0.0] * 1023),
        json.dumps([SECRET] + [0.0] * 1023),
        json.dumps([float("nan")] + [0.0] * 1023),
        json.dumps([float("inf")] + [0.0] * 1023),
    ],
)
def test_invalid_query_never_opens_repository(payload, boundary, capsys):
    Path("query.json").write_text(payload)
    assert cli.main(arguments(CASES[5])) == 2
    boundary.reader.assert_called_once_with(Path("query.json"))
    boundary.settings.assert_not_called()
    boundary.factory.assert_not_called()
    boundary.writer.assert_not_called()
    assert boundary.repo.mock_calls == []
    assert SECRET not in capsys.readouterr().err


def test_missing_query_never_opens_repository(boundary):
    Path("query.json").unlink()
    assert cli.main(arguments(CASES[5])) == 2
    boundary.factory.assert_not_called()
    boundary.settings.assert_not_called()
    assert boundary.repo.mock_calls == []


def test_oversized_resolve_batch_never_opens_repository(boundary):
    assert cli.main(arguments(CASES[6]) + [CHUNK] * 1000) == 2
    assert_untouched(boundary)


@pytest.mark.parametrize(
    "case,extra,expected",
    [
        (CASES[2], ["--ttl-seconds", "1"], ("p", 1)),
        (CASES[2], ["--ttl-seconds", "60"], ("p", 60)),
        (CASES[3], ["--ttl-seconds", "60"], (TOKEN, 60)),
        (CASES[5], ["--k", "50"], (TOKEN, "p", VECTOR, 50)),
        (CASES[1], ["--expected-index-revision", "12"], (GENERATION, "p", 12)),
    ],
)
def test_numeric_boundaries_are_forwarded(case, extra, expected, boundary):
    assert cli.main(arguments(case) + extra) == 0
    assert boundary.repo.mock_calls == [call.__getattr__(case[2])("o", "s", *expected)]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_repository_failure_is_sanitized_and_does_not_claim_commit(case, boundary, capsys):
    getattr(boundary.repo, case[2]).side_effect = RuntimeError(SECRET)
    assert cli.main(arguments(case)) == 2
    assert boundary.repo.mock_calls == [call.__getattr__(case[2])("o", "s", *case[3])]
    boundary.writer.assert_not_called()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "committed" not in captured.err
    assert SECRET not in captured.err and "Traceback" not in captured.err


@pytest.mark.parametrize("dependency", ["settings", "factory", "reader"])
def test_configuration_constructor_and_input_errors_are_sanitized(dependency, boundary, capsys):
    getattr(boundary, dependency).side_effect = RuntimeError(SECRET)
    case = CASES[5] if dependency == "reader" else CASES[0]
    assert cli.main(arguments(case)) == 2
    assert boundary.repo.mock_calls == []
    boundary.writer.assert_not_called()
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_receipt_write_failure_distinguishes_committed_operations(case, boundary, capsys):
    boundary.writer.side_effect = OSError(SECRET)
    assert cli.main(arguments(case)) == (3 if case[0] in MUTATIONS else 2)
    assert boundary.repo.mock_calls == [call.__getattr__(case[2])("o", "s", *case[3])]
    boundary.writer.assert_called_once()
    error = capsys.readouterr().err
    assert ("write committed; receipt unavailable" in error) == (case[0] in MUTATIONS)
    assert SECRET not in error and "Traceback" not in error
    if case[0] == "acquire":
        assert "not idempotent" in error and "expire" in error and "capacity" in error
        assert "same input/key" not in error
    elif case[0] == "activate":
        assert "same expected revision, generation and profile" in error
    elif case[0] == "renew":
        assert "expired lease cannot be revived" in error
    elif case[0] == "release":
        assert "may return false" in error


@pytest.mark.parametrize("case", CASES, ids=lambda c: c[0])
def test_real_receipt_write_failure_keeps_exit_code_boundary(case, boundary, capsys):
    assert cli.main(arguments(case, "missing/receipt.json")) == (3 if case[0] in MUTATIONS else 2)
    assert boundary.repo.mock_calls == [call.__getattr__(case[2])("o", "s", *case[3])]
    boundary.writer.assert_called_once()
    assert not Path("missing/receipt.json").exists()
    error = capsys.readouterr().err
    assert ("receipt unavailable" in error) == (case[0] in MUTATIONS)
    if case[0] == "acquire":
        assert "not idempotent" in error and "expire" in error


@pytest.mark.parametrize("case", [CASES[0], CASES[2]], ids=lambda c: c[0])
def test_saved_receipt_exits_zero_with_real_broken_stdout_pipe(case, tmp_path):
    # Repository calls are offline doubles; stdout, JSON persistence and Python
    # interpreter shutdown are real, including the final buffered-stream flush.
    script = """
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import psycopg
from vka_core import index_cli as cli

database = Mock()
psycopg.connect = database
repo = Mock(spec=["status", "acquire"])
repo.status.return_value = {"active_generation_id": None}
repo.acquire.return_value = {"lease_token": "22222222-2222-4222-8222-222222222222"}
cli._repository = Mock(return_value=repo)
cli.load_settings = lambda: SimpleNamespace(
    database_url=SimpleNamespace(get_secret_value=lambda: "offline")
)
code = cli.main(sys.argv[1:])
expected = call.status("o", "s") if sys.argv[1] == "status" else call.acquire("o", "s", "p", 30)
assert repo.mock_calls == [expected]
cli._repository.assert_called_once_with("offline")
database.assert_not_called()
raise SystemExit(code)
"""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("VKA_")}
    env.pop("PYTHONUNBUFFERED", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    reader, writer = os.pipe()
    os.close(reader)
    try:
        run = subprocess.run(
            [sys.executable, "-c", script, *arguments(case)],
            cwd=tmp_path,
            env=env,
            stdout=writer,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
        )
    finally:
        os.close(writer)
    assert run.returncode == 0, run.stderr
    assert run.stderr == ""
    expected = {"lease_token": TOKEN} if case[0] == "acquire" else {"active_generation_id": None}
    assert json.loads((tmp_path / "receipt.json").read_text()) == expected


def test_output_race_does_not_overwrite_existing_receipt(boundary, monkeypatch, capsys):
    def acquired(*args):
        Path("receipt.json").write_text("keep")
        return {"lease_token": TOKEN}

    boundary.repo.acquire.side_effect = acquired
    assert cli.main(arguments(CASES[2])) == 3
    boundary.repo.acquire.assert_called_once_with("o", "s", "p", 30)
    assert Path("receipt.json").read_text() == "keep"
    assert "not idempotent" in capsys.readouterr().err


def test_serialization_failure_after_acquire_is_code_three(boundary, capsys):
    boundary.repo.acquire.return_value = {"invalid": float("nan")}
    assert cli.main(arguments(CASES[2])) == 3
    boundary.repo.acquire.assert_called_once_with("o", "s", "p", 30)
    assert not Path("receipt.json").exists()
    assert "not idempotent" in capsys.readouterr().err


def test_help_does_not_load_configuration_or_repository(boundary, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    assert_untouched(boundary)
    assert "acquire" in capsys.readouterr().out
