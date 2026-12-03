"""Real PG17 cancellation at restore ownership and durable receipt boundaries."""

import json
import sys

import pytest
from test_migration_cli_e2e_pg import (
    REPO,
    _any_pg_running,
    _cli,
    _restore_args,
    _run,
    _stderr_json,
    owned_e2e_area,  # noqa: F401 -- imported pytest fixture dependency
    prepared_migration,  # noqa: F401 -- imported pytest fixture
)
from vka_core.migration_receipt import read_receipt


@pytest.mark.parametrize(
    "boundary",
    ["target_start", "source_start", "target_stop", "source_stop",
     "rows", "final_receipt", "success_commit", "total_budget",
     "target_cleanup_entry", "source_cleanup_entry", "first_config", "sql006_target_stop",
     "target_cleanup_sigterm_entry", "source_cleanup_sigterm_entry",
     "ready_replaced_target",
     "sql006_sigchld_ignore_success", "sql006_sigchld_ignore_final_check_failure",
     "preexisting_source", "spaces", "cleanup_failure_before_unlock",
     "start_race_source", "identity_capture", "replaced_source", "late_replaced_source"],
)
def test_restore_deadline_fails_consistently_and_stops_owned_pg(
    prepared_migration, boundary,  # noqa: F811 -- pytest fixture injection
):
    area = prepared_migration
    # Keep Unix socket paths below the platform limit even for long case IDs.
    target_name = ("target-with spaces" if boundary == "spaces"
                   else "target-" + boundary)
    if boundary == "sql006_sigchld_ignore_success":
        target_name = "target-ignore-success"
    elif boundary == "sql006_sigchld_ignore_final_check_failure":
        target_name = "target-ignore-final-check"
    elif boundary == "cleanup_failure_before_unlock":
        target_name = "target-cleanup-failure"
    target = area["base"] / target_name
    args = _restore_args(
        area, area["source"], target, area["preflight"], area["manifest"],
        area["dump"], area["binding"], area["binding_sha"],
    )
    if boundary in ("sql006_target_stop", "preexisting_source", "spaces",
                    "start_race_source", "identity_capture", "replaced_source",
                    "sql006_sigchld_ignore_success",
                    "sql006_sigchld_ignore_final_check_failure",
                    "late_replaced_source"):
        _cli(*args)
        _, digest = read_receipt(target)
        args = ["migrate-sql006", "--root", target, "--expected-receipt-sha256", digest]
    prior_pid = None
    if boundary == "preexisting_source":
        result = _run([
            area["pg_bin"] / "pg_ctl", "-D", area["source"] / "pgdata",
            "-l", area["source"] / "postgres.log", "-w", "start",
        ], cwd=REPO)
        assert result.returncode == 0, result.stderr
        prior_pid = (area["source"] / "pgdata/postmaster.pid").read_text().splitlines()[0]
    prefix = area["cli_entry"].read_text().split("raise SystemExit(local.main", 1)[0]
    # These hooks inject real process signals at owned lifecycle boundaries.
    hooks = '''
import signal, time
import vka_core.migration_rows as rows
boundary = BOUNDARY
events = []
def alarm(label):
    events.append(label)
    os.kill(os.getpid(), signal.SIGALRM)
if boundary in ("target_start", "source_start"):
    source = boundary.startswith("source")
    original = local._launch_migration_postgres
    def launch(entry):
        result = original(entry)
        same_root = (entry["spec"]["root"] == SOURCE_PATH) == source
        if same_root and not events:
            alarm(boundary)
        return result
    local._launch_migration_postgres = launch
elif boundary in ("target_stop", "source_stop", "sql006_target_stop"):
    source = boundary == "source_stop"
    original = local._stop_owned_migration_postgres
    def stop(entry, **kwargs):
        result = original(entry, **kwargs)
        same_root = (entry["spec"]["root"] == SOURCE_PATH) == source
        if same_root and not events:
            alarm(boundary)
        return result
    local._stop_owned_migration_postgres = stop
elif boundary.endswith("cleanup_entry"):
    import inspect
    name = "source_database" if boundary.startswith("source") else "database"
    function = getattr(local, name).__wrapped__
    lines, first = inspect.getsourcelines(function)
    fragment = "if migration_owner is not None:"
    line_number = first + max(i for i, line in enumerate(lines) if fragment in line)
    def trace(frame, event, arg):
        if event == "line" and frame.f_code is function.__code__ and frame.f_lineno == line_number:
            sys.settrace(None)
            alarm(boundary)
        return trace
    sys.settrace(trace)
elif boundary.endswith("cleanup_sigterm_entry"):
    original = local._cleanup_migration_postgres
    source = boundary.startswith("source")
    def interrupt_cleanup(ownership):
        same_root = any((entry["spec"]["root"] == SOURCE_PATH) == source
                        for entry in ownership)
        if same_root and not events:
            events.append(boundary)
            os.kill(os.getpid(), signal.SIGTERM)
        return original(ownership)
    local._cleanup_migration_postgres = interrupt_cleanup
elif boundary == "ready_replaced_target":
    original_run_command = local.run_command
    target_root = Path(sys.argv[sys.argv.index("--root") + 1])
    pg_bin = Path(sys.argv[sys.argv.index("--pg-bin") + 1])
    def target_state(port):
        with local.psycopg.connect(local.dsn(target_root, port=port)) as conn:
            return {
                "catalog_count": conn.execute(
                    "SELECT count(*) FROM pg_catalog.pg_class"
                ).fetchone()[0],
                "datallowconn": conn.execute(
                    "SELECT datallowconn FROM pg_catalog.pg_database "
                    "WHERE datname = 'postgres'"
                ).fetchone()[0],
            }
    def replace_before_restore(command, **kwargs):
        if Path(command[0]).name == "pg_restore" and not events:
            runtime_port = int(kwargs["env"]["PGPORT"])
            event = {
                "case": boundary,
                "stage": "ready_before_pg_restore_connection",
                "runtime_port": runtime_port,
                "owned_pid": local._postmaster_pid(target_root),
                "before": target_state(runtime_port),
            }
            events.append(event)
            result = local.subprocess.run(
                [
                    pg_bin / "pg_ctl", "-D", target_root / "pgdata", "-l",
                    target_root / "postgres.log", "-w", "restart",
                ],
                cwd=os.getcwd(),
                env=local.clean_env(),
                stdin=local.subprocess.DEVNULL,
                stdout=local.subprocess.PIPE,
                stderr=local.subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            event["restart_returncode"] = result.returncode
            event["restart_stderr"] = result.stderr
            event["postgres_log_tail"] = (
                target_root.joinpath("postgres.log").read_text(errors="replace")[-3000:]
            )
            assert result.returncode == 0, result.stderr
            event.update(
                stage="replacement_started",
                pid=local._postmaster_pid(target_root),
                replacement_port=int(
                    (target_root / "pgdata/postmaster.pid").read_text().splitlines()[3]
                ),
                restart_options=(target_root / "pgdata/postmaster.opts").read_text(),
            )
            try:
                return original_run_command(command, **kwargs)
            except local.LocalError as exc:
                event["restore_error"] = str(exc)
                event["after"] = target_state(event["replacement_port"])
                raise
        return original_run_command(command, **kwargs)
    local.run_command = replace_before_restore
elif boundary in ("sql006_sigchld_ignore_success", "sql006_sigchld_ignore_final_check_failure"):
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    if boundary.endswith("final_check_failure"):
        original_validate = local._validate_source_unchanged
        def fail_final_check(*args, **kwargs):
            original_validate(*args, **kwargs)
            if not events:
                events.append(boundary)
                local.fail("injected_final_source_check_failure")
        local._validate_source_unchanged = fail_final_check
elif boundary == "first_config":
    original = os.open
    target_root = Path(sys.argv[sys.argv.index("--root") + 1])
    def open_file(path, flags, *args, **kwargs):
        result = original(path, flags, *args, **kwargs)
        if Path(path) == target_root / "local.json" and flags & os.O_EXCL and not events:
            alarm("first_config")
        return result
    os.open = open_file
elif boundary == "preexisting_source":
    original = local._source_validate_postgres
    def validate(spec, config):
        if spec["root"] == SOURCE_PATH and not events:
            alarm("preexisting_source")
        return original(spec, config)
    local._source_validate_postgres = validate
elif boundary == "start_race_source":
    original = local._launch_migration_postgres
    def competing_start(entry):
        spec = entry["spec"]
        if spec["root"] == SOURCE_PATH and not events:
            local._source_command(
                spec, "-l", str(Path(spec["root"]) / "postgres.log"), "-w", "start",
            )  # Independent pg_ctl start wins before our direct child.
            events.append({"case": boundary, "pid": local._postmaster_pid(Path(spec["root"]))})
        return original(entry)
    local._launch_migration_postgres = competing_start
elif boundary == "identity_capture":
    from vka_core import local_process_probe
    original = local_process_probe.identity
    def unavailable(pid):
        if not events:
            events.append({"case": boundary, "pid": pid})
            raise local_process_probe.ProcessProbeError("injected_unavailable")
        return original(pid)
    local_process_probe.identity = unavailable
elif boundary == "replaced_source":
    original = local._stop_owned_migration_postgres
    def replace_before_stop(entry, **kwargs):
        spec, owned_pid = entry["spec"], entry["process"].pid
        if spec["root"] == SOURCE_PATH and not events:
            os.kill(owned_pid, signal.SIGINT)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    local._source_status_stopped(spec)
                    if not (Path(spec["pgdata"]) / "postmaster.pid").exists():
                        break
                except local.LocalError:
                    pass
                time.sleep(0.05)
            else:
                raise AssertionError("owned PostgreSQL did not stop")
            local._source_command(
                spec, "-l", str(Path(spec["root"]) / "postgres.log"), "-w", "start",
            )
            new_pid = local._postmaster_pid(Path(spec["root"]))
            assert new_pid != owned_pid
            events.append({"case": boundary, "pid": new_pid, "old_pid": owned_pid})
        return original(entry, **kwargs)
    local._stop_owned_migration_postgres = replace_before_stop
elif boundary == "late_replaced_source":
    original = local._stop_owned_migration_postgres
    def replace_after_reap(entry, **kwargs):
        result = original(entry, **kwargs)
        spec = entry["spec"]
        if spec["root"] == SOURCE_PATH and not events:
            local._source_command(
                spec, "-l", str(Path(spec["root"]) / "postgres.log"), "-w", "start",
            )
            new_pid = local._postmaster_pid(Path(spec["root"]))
            assert new_pid != entry["process"].pid
            events.append({"case": boundary, "pid": new_pid})
        return result
    local._stop_owned_migration_postgres = replace_after_reap
elif boundary == "spaces":
    pass
elif boundary == "rows":
    original = rows._read_next
    def read_next(*args, **kwargs):
        result = original(*args, **kwargs)
        if not events:
            alarm("rows")
        return result
    rows._read_next = read_next
elif boundary in ("final_receipt", "cleanup_failure_before_unlock"):
    original = local._write_migration_receipt_and_config
    def write(root, receipt, expected):
        result = original(root, receipt, expected)
        if receipt["phase"] == "restored" and not events:
            alarm(boundary)
        return result
    local._write_migration_receipt_and_config = write
    if boundary == "cleanup_failure_before_unlock":
        from contextlib import contextmanager
        from vka_core.migration_receipt import read_receipt
        original_locked = local.locked_roots
        @contextmanager
        def locks(source, target):
            with original_locked(source, target):
                try:
                    yield
                finally:
                    receipt, digest = read_receipt(target)
                    config = local.read_json(target / "local.json")
                    events.append({
                        "phase_before_unlock": receipt["phase"],
                        "reason_before_unlock": receipt["failure_reason"],
                        "digest_matches_before_unlock": (
                            config[local.MIGRATION_CONFIG_KEY] == digest
                        ),
                    })
        local.locked_roots = locks
        actual_cleanup = local._cleanup_migration_postgres
        post_alarm_cleanup_calls = 0
        def cleanup(ownership):
            global post_alarm_cleanup_calls
            if events:
                post_alarm_cleanup_calls += 1
                if post_alarm_cleanup_calls == 2:
                    local.fail("injected_cleanup_unverified")
            return actual_cleanup(ownership)
        local._cleanup_migration_postgres = cleanup
elif boundary == "success_commit":
    original = signal.setitimer
    def disarm(which, seconds, *args):
        if seconds == 0 and not events:
            alarm("success_commit")
        return original(which, seconds, *args)
    signal.setitimer = disarm
else:
    original_setitimer = signal.setitimer
    budgets = []
    def controlled_timer(which, seconds, *args):
        if seconds:
            budgets.append((which, seconds))
            return (0.0, 0.0)
        return original_setitimer(which, seconds, *args)
    signal.setitimer = controlled_timer
    original_create, original_copy = local.create_root, local._copy_migration_dump
    def create(*args, **kwargs):
        result = original_create(*args, **kwargs)
        events.append("create_root")
        return result
    def copy(*args, **kwargs):
        result = original_copy(*args, **kwargs)
        events.append("copy_dump")
        assert budgets == [(signal.ITIMER_REAL, 1800)], budgets
        events.append("budget_once")
        os.kill(os.getpid(), signal.SIGALRM)
        return result
    local.create_root, local._copy_migration_dump = create, copy
result = local.main(sys.argv[1:])
if boundary.startswith("sql006_sigchld_ignore_"):
    events.append({
        "returncode": result,
        "sigchld_restored": signal.getsignal(signal.SIGCHLD) == signal.SIG_IGN,
    })
Path(EVENTS_PATH).write_text(json.dumps(events))
raise SystemExit(result)
'''
    evidence = area["base"] / "deadline-events.json"
    script = area["base"] / "deadline-cli.py"
    hooks = (hooks.replace("BOUNDARY", repr(boundary))
             .replace("EVENTS_PATH", repr(str(evidence)))
             .replace("SOURCE_PATH", repr(str(area["source"]))))
    script.write_text(prefix + "import os, json\n" + hooks)
    script.chmod(0o600)
    result = _run([sys.executable, script, *args], cwd=REPO, timeout=90)
    if boundary == "spaces":
        assert result.returncode == 0, result.stderr
        assert read_receipt(target)[0]["phase"] == "verified"
        assert not _any_pg_running(area["base"])
        for root in (area["source"], target):
            pgdata = root / "pgdata"
            options = (pgdata / "postmaster.opts").read_bytes()
            assert b'"port=5432"' in options
            restarted = _run(
                [
                    area["pg_bin"] / "pg_ctl",
                    "-D",
                    pgdata,
                    "-l",
                    root / "postgres.log",
                    "-w",
                    "restart",
                ],
                cwd=REPO,
                timeout=45,
            )
            assert restarted.returncode == 0, restarted.stderr
            pid_lines = (pgdata / "postmaster.pid").read_text().splitlines()
            assert pid_lines[3] == "5432"
            stopped = _run(
                [
                    area["pg_bin"] / "pg_ctl",
                    "-D",
                    pgdata,
                    "-m",
                    "fast",
                    "-w",
                    "stop",
                ],
                cwd=REPO,
                timeout=45,
            )
            assert stopped.returncode == 0, stopped.stderr
        assert not _any_pg_running(area["base"])
        return
    if boundary == "sql006_sigchld_ignore_success":
        assert result.returncode == 0, result.stderr
        assert read_receipt(target)[0]["phase"] == "verified"
        assert json.loads(evidence.read_text()) == [
            {"returncode": 0, "sigchld_restored": True}
        ]
        assert not _any_pg_running(area["base"])
        return
    if boundary == "sql006_sigchld_ignore_final_check_failure":
        assert result.returncode == 2, result.stderr
        assert _stderr_json(result.stderr)["code"] == "injected_final_source_check_failure"
        assert read_receipt(target)[0]["failure_reason"] == "injected_final_source_check_failure"
        assert json.loads(evidence.read_text()) == [
            boundary,
            {"returncode": 2, "sigchld_restored": True},
        ]
        assert not _any_pg_running(area["base"])
        return
    assert result.returncode == 2, result.stderr
    unowned_cases = (
        "start_race_source", "replaced_source", "late_replaced_source", "ready_replaced_target",
    )
    reason = ("injected_cleanup_unverified" if boundary == "cleanup_failure_before_unlock"
              else "migration_postgres_identity_unverified" if boundary == "identity_capture"
              else "migration_postgres_stop_unverified" if boundary in unowned_cases
              else "local_operation_failed" if "cleanup_sigterm_entry" in boundary
              else "migration_deadline_exceeded")
    assert _stderr_json(result.stderr)["code"] == reason, (
        f"{result.stderr}\ndeadline events: {evidence.read_text()}"
    )
    expected_events = (["create_root", "copy_dump", "budget_once"]
                       if boundary == "total_budget" else [boundary])
    if boundary == "cleanup_failure_before_unlock":
        expected_events.append({
            "phase_before_unlock": "failed",
            "reason_before_unlock": "injected_cleanup_unverified",
            "digest_matches_before_unlock": True,
        })
    observed_events = json.loads(evidence.read_text())
    if boundary in unowned_cases or boundary == "identity_capture":
        if boundary == "ready_replaced_target":
            assert len(observed_events) == 1
            assert observed_events[0]["case"] == boundary
            assert observed_events[0]["stage"] == "replacement_started"
            prior_pid = str(observed_events[0]["pid"])
        else:
            assert len(observed_events) == 1
            assert observed_events[0]["case"] == boundary
            prior_pid = str(observed_events[0]["pid"])
    else:
        assert observed_events == expected_events
    receipt, digest = read_receipt(target)
    assert receipt["phase"] == "failed"
    expected_failure_reason = (
        "migration_restore_failed"
        if "cleanup_sigterm_entry" in boundary
        else reason
    )
    assert receipt["failure_reason"] == expected_failure_reason
    assert receipt["manual_recovery_required"] is True
    config = json.loads((target / "local.json").read_text())
    assert config["migration_state_sha256"] == digest
    assert config["restore_hold"] is True
    if boundary == "ready_replaced_target":
        event = observed_events[0]
        assert event["stage"] == "replacement_started"
        assert event["restore_error"] == "owned_command_failed"
        assert event["runtime_port"] != event["replacement_port"]
        assert event["before"] == event["after"]
        assert f"port={event['runtime_port']}" not in event["restart_options"]
        assert (target / "pgdata/postmaster.pid").read_text().splitlines()[0] == prior_pid
        assert (target / "pgdata/postmaster.pid").read_text().splitlines()[3] == str(
            event["replacement_port"]
        )
        status = _run(
            [area["pg_bin"] / "pg_ctl", "-D", target / "pgdata", "status"], cwd=REPO,
        )
        assert status.returncode == 0 and f"PID: {prior_pid}" in status.stdout
        stopped = _run(
            [area["pg_bin"] / "pg_ctl", "-D", target / "pgdata", "-m", "fast", "-w", "stop"],
            cwd=REPO,
        )
        assert stopped.returncode == 0, stopped.stderr
        assert not _any_pg_running(area["base"])
        assert not list((target / "socket").glob(".s.PGSQL.*"))
        return
    if boundary == "preexisting_source" or boundary in unowned_cases:
        assert (area["source"] / "pgdata/postmaster.pid").read_text().splitlines()[0] == prior_pid
        status = _run(
            [area["pg_bin"] / "pg_ctl", "-D", area["source"] / "pgdata", "status"], cwd=REPO,
        )
        assert status.returncode == 0 and f"PID: {prior_pid}" in status.stdout
        assert not (target / "pgdata/postmaster.pid").exists()
        return  # Fixture later stops the independently owned, still-live source.
    if boundary == "identity_capture":
        assert not _any_pg_running(area["base"])
        for root in (area["source"], target):
            assert not (root / "pgdata/postmaster.pid").exists()
            assert not list((root / "socket").glob(".s.PGSQL.*"))
        return
    assert not _any_pg_running(area["base"])
    for root in (area["source"], target):
        assert not (root / "pgdata/postmaster.pid").exists()
        assert not list((root / "socket").glob(".s.PGSQL.*"))
