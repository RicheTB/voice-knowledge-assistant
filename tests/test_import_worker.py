"""Offline import dispatch/fencing tests; no PostgreSQL or real model access."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import pytest
from vka_core import local_encoding
from vka_core.queue import QueueError
from vka_core.vector_store import VectorError
from vka_worker import main as worker

ARGS = ["--imports", "--once", "--model-root", "missing-model", "--assets", "missing-assets"]


@pytest.fixture
def imports(monkeypatch):
    calls = []
    task = {"id": uuid4(), "lease_token": uuid4()}
    payload = {
        "documents": [
            {"chunks": [{"text": "first"}, {"text": "second"}]},
            {"chunks": [{"text": "third"}]},
        ]
    }

    class ImportJobError(RuntimeError):
        pass

    class Repository:
        def __init__(self, dsn):
            calls.append("construct")

        def recover_imports(self):
            calls.append("recover")

        def claim_import(self, worker_id):
            calls.append("claim")
            return task

        def payload(self, task_id, token):
            assert (task_id, token) == (task["id"], task["lease_token"])
            calls.append("payload")
            return payload

        def heartbeat(self, task_id, token):
            assert (task_id, token) == (task["id"], task["lease_token"])
            calls.append("heartbeat")
            return True

        def publish(self, task_id, token, vectors, *, stop=None):
            assert (task_id, token) == (task["id"], task["lease_token"])
            assert vectors == [[1.0] + [0.0] * 1023] * 3
            assert stop is not None and not stop.is_set()
            calls.append("publish")
            return {"generation_id": str(uuid4())}

        def fail_import(self, task_id, token, code):
            assert (task_id, token) == (task["id"], task["lease_token"])
            calls.append(("fail", code))
            return True

    module = ModuleType("vka_core.import_jobs")
    module.ImportJobError = ImportJobError
    module.ImportRepository = Repository
    monkeypatch.setitem(sys.modules, "vka_core.import_jobs", module)
    monkeypatch.setenv("VKA_DATABASE_URL", "postgresql://synthetic-secret@unused.invalid/vka")

    def encoder(texts, model_root, assets, heartbeat, stop):
        calls.append("encode")
        assert texts == ["first", "second", "third"]
        assert model_root == Path("missing-model") and assets == Path("missing-assets")
        assert heartbeat()
        assert not stop.is_set()
        return [[1.0] + [0.0] * 1023] * 3

    monkeypatch.setattr(local_encoding, "encode_vectors", encoder)
    return SimpleNamespace(calls=calls, repository=Repository, error=ImportJobError)


def test_import_dispatch_orders_snapshot_encoding_and_final_fence(imports, capsys):
    assert worker.main(ARGS) == 0
    assert imports.calls == [
        "construct",
        "recover",
        "claim",
        "payload",
        "encode",
        "heartbeat",
        "heartbeat",
        "publish",
    ]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Import published." in captured.err
    assert "synthetic-secret" not in captured.err


def test_empty_import_queue_does_not_check_model_or_migrate(imports, monkeypatch):
    monkeypatch.setattr(imports.repository, "claim_import", lambda *args: None)

    def forbidden(*args):
        pytest.fail("an empty queue must not load or validate any model")

    monkeypatch.setattr(local_encoding, "encode_vectors", forbidden)
    assert worker.main(ARGS) == 0
    assert imports.calls == ["construct", "recover"]


@pytest.mark.parametrize("code", ["encoding_failed", "resource_limit", "monitor_failed"])
def test_encoding_failures_use_only_current_token_and_static_code(imports, monkeypatch, code):
    def fail(*args):
        raise local_encoding.EncodingError(code)

    monkeypatch.setattr(local_encoding, "encode_vectors", fail)
    assert worker.main(ARGS) == 2
    assert imports.calls[-1] == ("fail", code)
    assert "publish" not in imports.calls


@pytest.mark.parametrize("code", ["stopped", "lease_lost"])
def test_interrupted_encoding_leaves_lease_for_recovery(imports, monkeypatch, code):
    def fail(*args):
        raise local_encoding.EncodingError(code)

    monkeypatch.setattr(local_encoding, "encode_vectors", fail)
    assert worker.main(ARGS) == 2
    assert imports.calls == ["construct", "recover", "claim", "payload"]


def test_stop_after_encoding_cannot_publish(imports, monkeypatch):
    def stopped(texts, root, assets, heartbeat, stop):
        stop.set()
        return []

    monkeypatch.setattr(local_encoding, "encode_vectors", stopped)
    assert worker.main(ARGS) == 2
    assert imports.calls == ["construct", "recover", "claim", "payload"]


def test_final_heartbeat_rejection_cannot_publish(imports, monkeypatch):
    calls = 0

    def heartbeat(*args):
        nonlocal calls
        calls += 1
        return calls == 1  # During encoding succeeds; the final fence rejects.

    monkeypatch.setattr(imports.repository, "heartbeat", heartbeat)
    assert worker.main(ARGS) == 2
    assert "publish" not in imports.calls and not any(isinstance(c, tuple) for c in imports.calls)


def test_publish_receives_same_stop_event_and_can_reject_stop(imports, monkeypatch, capsys):
    encoded_stop = []

    def encoder(texts, root, assets, heartbeat, stop):
        encoded_stop.append(stop)
        return [[1.0] + [0.0] * 1023] * 3

    def publish(self, task_id, token, vectors, *, stop=None):
        assert stop is encoded_stop[0]
        stop.set()  # Models stop arriving while publication waits for its lock.
        raise imports.error("stopped")

    monkeypatch.setattr(local_encoding, "encode_vectors", encoder)
    monkeypatch.setattr(imports.repository, "publish", publish)
    assert worker.main(ARGS) == 2
    assert not any(isinstance(call, tuple) for call in imports.calls)
    assert "Import published." not in capsys.readouterr().err


def test_vector_publication_rollback_marks_index_failed_once(imports, monkeypatch, capsys):
    attempts = []

    def publish(*args, stop=None):
        attempts.append("publish")
        raise VectorError("private-capacity-error-DSN-and-body")

    monkeypatch.setattr(imports.repository, "publish", publish)
    assert worker.main(ARGS) == 2
    assert attempts == ["publish"]
    assert imports.calls[-1] == ("fail", "index_failed")
    captured = capsys.readouterr()
    assert "code=index_failed" in captured.err
    assert "private-capacity-error-DSN-and-body" not in captured.out + captured.err
    assert "Traceback" not in captured.err


def test_unknown_publish_commit_never_marks_failed_or_retries(imports, monkeypatch, capsys):
    attempts = []

    def publish(*args, stop=None):
        attempts.append("publish")
        raise QueueError("private-unknown-commit-DSN-and-body")

    monkeypatch.setattr(imports.repository, "publish", publish)
    assert worker.main(ARGS) == 2
    assert attempts == ["publish"]
    assert not any(isinstance(call, tuple) for call in imports.calls)
    captured = capsys.readouterr()
    assert "private-unknown-commit-DSN-and-body" not in captured.out + captured.err
    assert "Traceback" not in captured.err


def test_vector_error_during_failure_recording_is_also_redacted(imports, monkeypatch, capsys):
    def publish(*args, stop=None):
        raise VectorError("private-index-error")

    def fail(*args):
        raise VectorError("private-secondary-error")

    monkeypatch.setattr(imports.repository, "publish", publish)
    monkeypatch.setattr(imports.repository, "fail_import", fail)
    assert worker.main(ARGS) == 2
    captured = capsys.readouterr()
    assert "private-" not in captured.out + captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("operation", ["payload", "heartbeat", "publish", "fail_import"])
def test_repository_failures_are_redacted_and_not_retried(imports, monkeypatch, capsys, operation):
    attempts = []

    def broken(*args, **kwargs):
        attempts.append(operation)
        raise imports.error("private-DSN-path-and-body")

    monkeypatch.setattr(imports.repository, operation, broken)
    if operation == "fail_import":

        def failed_encoding(*args):
            raise local_encoding.EncodingError("encoding_failed")

        monkeypatch.setattr(local_encoding, "encode_vectors", failed_encoding)
    assert worker.main(ARGS) == 2
    assert attempts == [operation]
    captured = capsys.readouterr()
    assert "private-DSN-path-and-body" not in captured.out + captured.err
    assert "Traceback" not in captured.err
    assert ("fail", "encoding_failed") not in imports.calls


def test_import_arguments_require_explicit_database_and_assets(monkeypatch, capsys):
    assert worker.main(["--imports", "--once"]) == 2
    assert "requires --model-root and --assets" in capsys.readouterr().err
    assert worker.main(ARGS) == 2
    assert "VKA_DATABASE_URL is required" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        worker.main(["--imports", "--queue"])
    assert exc.value.code == 2
    assert worker.main(["--once", "--assets", "private-path"]) == 2
    assert "private-path" not in capsys.readouterr().err


def test_offline_mode_ignores_database_and_never_constructs_imports(imports, capsys):
    assert worker.main(["--once"]) == 0
    assert imports.calls == []
    assert "no tasks processed" in capsys.readouterr().err


def test_noop_mode_still_uses_only_noop_methods(imports, monkeypatch):
    calls = []

    class NoopRepository:
        def __init__(self, dsn):
            calls.append("construct")

        def recover_expired(self):
            calls.append("recover")

        def claim(self, worker_id):
            calls.append("claim")
            return {"id": "noop", "lease_token": "token"}

        def complete(self, task_id, token):
            calls.append("complete")
            return True

    monkeypatch.setattr(worker, "QueueRepository", NoopRepository)
    assert worker.main(["--queue", "--once"]) == 0
    assert calls == ["construct", "recover", "claim", "complete"]
    assert imports.calls == []


SIGNAL_HARNESS = """
import json, sys, types
from pathlib import Path
from vka_core import local_encoding
from vka_worker.main import main
state = Path(sys.argv[1])
module = types.ModuleType('vka_core.import_jobs')
class ImportJobError(RuntimeError):
    pass
class Repository:
    def __init__(self, dsn):
        pass
    def recover_imports(self):
        pass
    def claim_import(self, worker_id):
        return {'id': 'synthetic', 'lease_token': 'token'}
    def payload(self, *args):
        return {'documents': [{'chunks': [{'text': 'private-text'}]}]}
    def heartbeat(self, *args):
        return True
    def publish(self, *args, stop=None):
        state.with_suffix('.published').touch()
    def fail_import(self, *args):
        state.with_suffix('.failed').touch()
module.ImportJobError = ImportJobError
module.ImportRepository = Repository
sys.modules['vka_core.import_jobs'] = module
local_encoding._child_command = lambda source, output, root, assets: [
    sys.executable, '-c', 'import time; time.sleep(60)', str(source), str(output)
]
start = local_encoding._start_child
def tracked(command):
    child = start(command)
    temporary = state.with_suffix('.tmp')
    temporary.write_text(json.dumps({'pid': child.pid, 'directory': str(Path(command[-1]).parent)}))
    temporary.replace(state)
    return child
local_encoding._start_child = tracked
raise SystemExit(main([
    '--imports', '--once', '--assets', 'unused', '--model-root', 'unused'
]))
"""


@pytest.mark.parametrize("stop_signal", [signal.SIGINT, signal.SIGTERM])
def test_real_worker_signal_reaps_encoding_child_and_removes_private_files(tmp_path, stop_signal):
    state = tmp_path / "state.json"
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("VKA_")}
    env.update(
        VKA_DATABASE_URL="postgresql://synthetic-secret@unused.invalid/vka", TMPDIR=str(tmp_path)
    )
    process = subprocess.Popen(
        [sys.executable, "-c", SIGNAL_HARNESS, str(state)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    child = None
    try:
        deadline = time.monotonic() + 5
        while not state.exists() and time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.01)
        assert state.exists()
        child = json.loads(state.read_text())
        process.send_signal(stop_signal)
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 2, stderr
        assert "code=stopped" in stderr
        assert "private-text" not in stdout + stderr
        assert "synthetic-secret" not in stdout + stderr
        assert not state.with_suffix(".published").exists()
        assert not state.with_suffix(".failed").exists()
        assert not Path(child["directory"]).exists()
        with pytest.raises(ProcessLookupError):
            os.kill(child["pid"], 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=3)
        if child is not None:
            try:
                os.killpg(child["pid"], signal.SIGKILL)
            except ProcessLookupError:
                pass
