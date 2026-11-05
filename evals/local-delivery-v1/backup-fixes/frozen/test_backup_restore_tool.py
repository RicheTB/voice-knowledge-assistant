"""Offline boundary tests; real pg_dump/restore evidence comes from the script.

These tests never connect to PG. The executable's built-in negative probes run
against its own fresh PG17 target, including actual pg_restore rollback.
"""

import importlib.util
import json
import os
import stat
from argparse import Namespace
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify_backup_restore.py"


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("dev015_backup_tool", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_environment_drops_libpq_and_project_redirection(tool):
    poison = {
        "PGHOST": "unowned",
        "PGSERVICE": "unowned",
        "PGSERVICEFILE": "/secret",
        "PGOPTIONS": "unsafe",
        "PGPASSFILE": "/secret",
        "PGSSLKEY": "/secret",
        "pghostaddr": "unowned",
        "VKA_DATABASE_URL": "secret",
        "VKA_API_TOKEN": "secret",
        "LIBPQ_PATH": "/unowned",
        "LD_PRELOAD": "/unowned",
        "DYLD_LIBRARY_PATH": "/unowned",
        "OPENSSL_CONF": "/secret",
        "OPENSSL_MODULES": "/unowned",
        "SSLKEYLOGFILE": "/secret",
        "SSL_CERT_FILE": "/secret",
        "SSL_CERT_DIR": "/secret",
        "KRB5_CONFIG": "/secret",
        "KRB5CCNAME": "/secret",
        "KRB5_KTNAME": "/secret",
        "LDAPCONF": "/secret",
        "PYTHONPATH": "/unowned",
        "PYTHONHOME": "/unowned",
        "GSS_USE_PROXY": "1",
    }
    env = {**poison, "PATH": "/bin", "LANG": "C", "HOME": "/unused"}
    assert tool.clean_environment(env) == {"PATH": "/bin", "LANG": "C", "HOME": "/unused"}
    assert env["PGHOST"] == "unowned"  # Caller-owned mapping is untouched.


@pytest.mark.parametrize("args", [[], ["--dsn", "secret"], ["--report", "/new", "--dsn", "secret"]])
def test_no_external_dsn_option(tool, args):
    with pytest.raises(SystemExit) as exc:
        tool.main(args)
    assert exc.value.code == 2


@pytest.mark.parametrize("flag", ["--assets", "--model-root"])
def test_model_arguments_must_be_paired(tool, tmp_path, flag):
    report = tmp_path / "unused.json"
    with pytest.raises(SystemExit) as exc:
        tool.main(["--report", str(report), flag, str(tmp_path)])
    assert exc.value.code == 2
    assert not report.exists()


def test_existing_failure_report_is_immutable(tool, tmp_path):
    report = tmp_path / "failure.json"
    original = b'{"status":"failed","stage":"original"}\n'
    report.write_bytes(original)
    assert tool.main(["--report", str(report)]) == 2
    assert report.read_bytes() == original


def test_report_requires_absolute_path(tool, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert tool.main(["--report", "relative.json"]) == 2
    assert not (tmp_path / "relative.json").exists()


def test_report_rejects_symlinks_and_symlink_ancestors(tool, tmp_path):
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("preserve")
    link = tmp_path / "link.json"
    link.symlink_to(sentinel)
    assert tool.main(["--report", str(link)]) == 2
    directory = tmp_path / "alias"
    directory.symlink_to(tmp_path, target_is_directory=True)
    assert tool.main(["--report", str(directory / "new.json")]) == 2
    assert sentinel.read_text() == "preserve"
    assert not (tmp_path / "new.json").exists()


def test_report_exclusive_reservation_and_permissions(tool, tmp_path):
    report = tmp_path / "private.json"
    descriptor = tool.open_report(report)
    try:
        assert stat.S_IMODE(report.stat().st_mode) == 0o600
        with pytest.raises(FileExistsError):
            tool.open_report(report)
    finally:
        os.close(descriptor)


def test_checksum_rejection_never_opens_target(tool, tmp_path):
    archive = tmp_path / "tampered.dump"
    archive.write_bytes(b"PGDMP tampered")

    class ForbiddenTarget:
        def connect(self, *args, **kwargs):
            pytest.fail("Checksum failure must precede all target connections")

    with pytest.raises(tool.VerificationError, match="^backup_checksum_mismatch$"):
        tool.restore_archive(ForbiddenTarget(), archive, "0" * 64)


def test_cleanup_marker_mismatch_never_controls_process(tool, tmp_path, monkeypatch):
    cluster = tool.OwnedCluster(tmp_path, "source", {})
    (cluster.root / tool.MARKER).write_text("different-owner")
    cluster.started = True
    monkeypatch.setattr(tool, "run_tool", lambda *a, **kw: pytest.fail("Unowned pg_ctl"))
    with pytest.raises(tool.VerificationError, match="^cluster_marker_changed$"):
        cluster.cleanup()
    assert cluster.root.is_dir()


def test_cleanup_failed_stop_preserves_data(tool, tmp_path, monkeypatch):
    cluster = tool.OwnedCluster(tmp_path, "target", {})
    cluster.data.mkdir()
    (cluster.data / "sentinel").write_text("owned recovery state")
    cluster.started = True

    def stop_fails(*args, **kwargs):
        raise tool.VerificationError("pg_tool_failed")

    monkeypatch.setattr(tool, "run_tool", stop_fails)
    with pytest.raises(tool.VerificationError, match="^pg_tool_failed$"):
        cluster.cleanup()
    assert (cluster.data / "sentinel").read_text() == "owned recovery state"


def test_no_arbitrary_database_name(tool, tmp_path):
    cluster = tool.OwnedCluster(tmp_path, "source", {})
    with pytest.raises(tool.VerificationError, match="^unowned_database$"):
        cluster.dsn("existing_user_db")
    with pytest.raises(tool.VerificationError, match="^unowned_database$"):
        cluster.create_database("existing_user_db")


def test_failure_report_static_and_environment_restored(tool, tmp_path, monkeypatch):
    evidence = tmp_path / "evidence"
    evidence.mkdir(mode=0o700)
    monkeypatch.setattr(tool, "EVIDENCE", evidence)
    monkeypatch.setenv("PGHOST", "synthetic-secret-should-not-appear")
    monkeypatch.setenv("VKA_DATABASE_URL", "synthetic-secret-should-not-appear")
    inherited = dict(os.environ)

    def fail_prerequisite(binary, args, env, **kwargs):
        assert "PGHOST" not in env and "VKA_DATABASE_URL" not in env
        assert env.get("HOME") == inherited.get("HOME")
        assert Path(env["DEV015_WORK_DIR"]).name == "config"
        assert Path(env["PGPASSFILE"]).read_bytes() == b""
        assert stat.S_IMODE(Path(env["PGPASSFILE"]).stat().st_mode) == 0o600
        raise RuntimeError("synthetic-secret-should-not-appear")

    monkeypatch.setattr(tool, "run_tool", fail_prerequisite)
    report = tmp_path / "failed.json"
    assert tool.main(["--report", str(report)]) == 1
    value = json.loads(report.read_text())
    assert value["status"] == "failed" and value["stage"] == "prerequisites"
    assert value["error_code"] == "verification_failed"
    assert value["snapshot_helper_sha256"] == tool.digest_file(tool.SNAPSHOT_HELPER)
    assert "synthetic-secret" not in report.read_text()
    assert os.environ == inherited
    assert not (Path(value["evidence_directory"]) / "config").exists()
    assert tool.main(["--report", str(report)]) == 2


def test_failed_operation_keeps_stage_when_cleanup_also_fails(tool, tmp_path, monkeypatch):
    evidence = tmp_path / "evidence"
    evidence.mkdir(mode=0o700)
    monkeypatch.setattr(tool, "EVIDENCE", evidence)
    monkeypatch.setattr(tool, "run_tool", lambda *a, **kw: b"PostgreSQL 17.11")
    cluster = tool.OwnedCluster

    class FailedCluster(cluster):
        def start(self):
            raise tool.VerificationError("fixture_start_failure")

        def cleanup(self):
            raise tool.VerificationError("fixture_stop_failure")

    monkeypatch.setattr(tool, "OwnedCluster", FailedCluster)
    value = {}
    tool.execute(value, Namespace(model_root=None, assets=None))
    assert value["status"] == "failed" and value["stage"] == "source_cluster_init"
    assert value["error_code"] == "fixture_start_failure"
    assert value["cleanup_failed"] and not value["cleanup"]["source"]["directory_removed"]
    assert (Path(value["evidence_directory"]) / "source" / tool.MARKER).is_file()


def test_negative_probe_does_not_mislabel_success_or_wrong_failure(tool):
    with pytest.raises(tool.VerificationError, match="^negative_was_accepted$"):
        tool.expect_failure("expected", lambda: None)

    def wrong_failure():
        raise tool.VerificationError("different_failure")

    with pytest.raises(tool.VerificationError, match="^unexpected_negative_result$"):
        tool.expect_failure("expected", wrong_failure)
