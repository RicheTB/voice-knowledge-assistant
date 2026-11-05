"""Independent DEV029 review: synthetic data only; no services or signals."""

import ast
import copy
import hashlib
import importlib.util
import json
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


local = module("reviewer_current", REPO / "scripts/local_mvp.py")
baseline = module("reviewer_base", HERE / "reviewer-baseline-local_mvp.py")


def artifacts(version):
    entry = {"sha256": "a" * 64, "bytes": 7}
    return dict(
        **{k: dict(entry) for k in ("assets", "launcher", "snapshot_helper", "pyproject", "uv_lock")},
        web={"index.html": dict(entry)},
        installed={"voice-knowledge-assistant": version, "external": "1.0.0"},
        python="3.11.16",
    )


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("forbidden process/database/network/signal boundary")

    for obj, name in ((local.subprocess, "Popen"), (local.psycopg, "connect"),
                      (local.signal, "signal"), (local.os, "kill"),
                      (local.socket, "socket")):
        monkeypatch.setattr(obj, name, forbidden)
    for m in (local, baseline):
        for name in ("create_root", "database", "run_command", "connect"):
            monkeypatch.setattr(m, name, forbidden)
        monkeypatch.setattr(m, "cancellation_signals", nullcontext)
        monkeypatch.setattr(m, "validate_inputs", lambda *a, **kw: None)
        monkeypatch.setattr(m, "version", lambda name: "0.27.0")
        monkeypatch.setattr(m, "artifact_state", lambda c: artifacts("0.27.0"))
    monkeypatch.setattr(local.os, "environ", {})
    monkeypatch.setattr(local.os, "umask", lambda value: None)


@pytest.fixture
def case(tmp_path):
    source = tmp_path / "backup"
    source.mkdir(mode=0o700)
    dump = source / "database.dump"
    dump.write_bytes(b"synthetic dump")
    dump.chmod(0o600)
    meta = dict(
        format=3, package_version="0.26.0", created_at="2026-11-06T00:00:00+00:00",
        snapshot_at="2026-11-06 00:00:00+00", elapsed_seconds=0.1,
        credentials_included=False, external_reconciliation_required=True,
        dump=local.sha_file(dump), resources=local.resources(),
        migrations={schema: {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in local.files("vka_core").joinpath(folder).iterdir()
                    if p.name.endswith(".sql")} for schema, folder in local.MIGRATIONS.items()},
        inventory={"synthetic-facts": "unknown-is-retained"}, artifacts=artifacts("0.26.0"),
        settings={**{k: str(tmp_path / k) for k in
                     ("pg_bin", "redis_bin", "web_dist", "model_root", "assets")},
                  "api_port": 18000},
    )
    args = SimpleNamespace(backup=source, root=tmp_path / "new", web_dist=None,
                           acknowledge_version_change=True)

    def save(raw=None):
        path = source / "manifest.json"
        path.write_bytes(json.dumps(meta).encode() if raw is None else raw)
        path.chmod(0o600)
        args.expected_manifest_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()

    save()
    return args, meta, save


@pytest.mark.parametrize("value", ["0.21.0", "0.22.1", "0.26.1", "0.27.0", "0.26.0+local"])
def test_cli_source_allowlist_is_exact(case, value):
    args, meta, save = case
    meta["package_version"] = meta["artifacts"]["installed"]["voice-knowledge-assistant"] = value
    save()
    with pytest.raises(local.LocalError, match="^upgrade_policy_rejected$"):
        local.upgrade_restore(args)
    assert not args.root.exists()


@pytest.mark.parametrize("raw", [b'{"format":3,"format":3}', b'{"a":{"x":1,"x":2}}'])
def test_digest_matched_duplicate_json_refuses(case, raw):
    args, _, save = case
    save(raw)
    with pytest.raises(local.LocalError, match="^duplicate_json_key$"):
        local.upgrade_restore(args)
    assert not args.root.exists()


@pytest.mark.parametrize("flag", ["--acknowledge-version-chan", "--expected-manifest-sha"])
def test_cli_rejects_abbreviated_confirmation_and_digest(case, flag):
    args, _, _ = case
    argv = ["upgrade-restore", "--root", str(args.root), "--backup", str(args.backup),
            "--expected-manifest-sha256", args.expected_manifest_sha256,
            "--acknowledge-version-change"]
    original = "--acknowledge-version-change" if "acknowledge" in flag else "--expected-manifest-sha256"
    argv[argv.index(original)] = flag
    with pytest.raises(SystemExit) as error:
        local.main(argv)
    assert error.value.code == 2 and not args.root.exists()


def test_web_override_does_not_mutate_manifest(case, monkeypatch):
    args, meta, _ = case
    before = (args.backup / "manifest.json").read_bytes()
    args.web_dist = args.root.parent / "new-web"
    captured = []
    monkeypatch.setattr(local, "restore_verified", lambda *a, **kw: captured.append((a, kw)))
    local.upgrade_restore(args)
    assert captured[0][0][3]["web_dist"] == str(args.web_dist)
    assert captured[0][0][3]["restore_hold"] is True
    assert meta["settings"]["web_dist"] != str(args.web_dist)
    assert (args.backup / "manifest.json").read_bytes() == before


def import_stubs(monkeypatch, m, root, fault=None):
    events = []

    def create(path, c):
        events.append("create")
        path.mkdir(mode=0o700)
        result = dict(c, ready=False, prerequisites=artifacts("0.27.0"))
        if fault == "initial-artifact":
            result["prerequisites"]["python"] = "3.11.99"
        m.write_new(path / "local.json", result)
        return result

    @contextmanager
    def database(c, **kw):
        events.append("database-enter")
        assert kw == {"verify": False}
        try:
            yield "123"
        finally:
            events.append("database-exit")

    def command(argv, **kw):
        events.append("pg-restore-stub")
        assert argv[1:6] == ["--exit-on-error", "--single-transaction", "--no-owner", "--no-acl", "--dbname=postgres"]
        assert kw["env"]["PGHOST"] == str(root / "socket")
        assert "VKA_DATABASE_URL" not in kw["env"]
        if fault == "import":
            m.fail("owned_command_failed")

    def facts(conn, meta):
        events.append("facts")
        if fault == "facts":
            m.fail("restored_facts_mismatch")
        if fault == "late-artifact":
            monkeypatch.setattr(m, "artifact_state", lambda c: artifacts("0.28.0"))
        if fault == "late-resources":
            monkeypatch.setattr(m, "resources", lambda: {"unexpected": "change"})

    monkeypatch.setattr(m, "create_root", create)
    monkeypatch.setattr(m, "database", database)
    monkeypatch.setattr(m, "connect", lambda path: nullcontext(object()))
    monkeypatch.setattr(m, "binary", lambda c, name: name)
    monkeypatch.setattr(m, "run_command", command)
    monkeypatch.setattr(m, "verify_restored", facts)
    return events


@pytest.mark.parametrize("fault", [None, "initial-artifact", "late-artifact", "late-resources", "import", "facts", "receipt"])
def test_full_upgrade_never_publishes_unverified_facts_or_runtime(case, monkeypatch, fault):
    args, _, _ = case
    original = {p.name: p.read_bytes() for p in args.backup.iterdir()}
    events = import_stubs(monkeypatch, local, args.root, fault)
    if fault == "receipt":
        write = local.write_new

        def fail_receipt(path, value):
            if path.name == "upgrade-receipt.json":
                raise OSError("synthetic-write-failure")
            return write(path, value)

        monkeypatch.setattr(local, "write_new", fail_receipt)
    if fault is None:
        result = local.upgrade_restore(args)
        assert result["status"] == "upgraded_stopped_hold"
        receipt = local.read_json(args.root / "upgrade-receipt.json")
        assert receipt["backup_manifest_sha256"] == args.expected_manifest_sha256
        assert receipt["policy"]["restore_hold"] is True
        assert (args.root / "upgrade-receipt.json").stat().st_mode & 0o777 == 0o600
    else:
        with pytest.raises((local.LocalError, OSError)):
            local.upgrade_restore(args)
        assert not (args.root / "upgrade-receipt.json").exists()
    cfg = local.read_json(args.root / "local.json")
    assert cfg["ready"] is (fault is None) and cfg["restore_hold"] is True
    assert {p.name: p.read_bytes() for p in args.backup.iterdir()} == original
    if fault == "initial-artifact":
        assert events == ["create"]
    else:
        assert events[-1] == "database-exit"


def test_dump_changed_after_initial_validation_is_rejected_before_database(case, monkeypatch):
    args, _, _ = case
    events = import_stubs(monkeypatch, local, args.root)
    create = local.create_root

    def replace_synthetic_dump(path, config):
        result = create(path, config)
        (args.backup / "database.dump").write_bytes(b"fixture-only concurrent change")
        return result

    monkeypatch.setattr(local, "create_root", replace_synthetic_dump)
    with pytest.raises(local.LocalError, match="^backup_hash_mismatch$"):
        local.upgrade_restore(args)
    assert events == ["create"]
    assert local.read_json(args.root / "local.json")["ready"] is False
    assert not (args.root / "upgrade-receipt.json").exists()


@pytest.mark.parametrize("fault", [None, "version", "resources", "artifacts", "dump", "import", "facts"])
def test_old_restore_differential_against_frozen_base(case, monkeypatch, fault):
    args, meta, save = case
    meta["package_version"] = "0.27.0"
    meta["artifacts"] = artifacts("0.27.0")
    if fault == "version":
        meta["package_version"] = "0.26.0"
    elif fault == "resources":
        meta["resources"] = {"vka_core/missing.py": "b" * 64}
    elif fault == "artifacts":
        meta["artifacts"]["launcher"]["sha256"] = "b" * 64
    elif fault == "dump":
        meta["dump"]["sha256"] = "b" * 64
    save()
    before = {p.name: p.read_bytes() for p in args.backup.iterdir()}
    results = []
    for m in (baseline, local):
        root = args.root.parent / m.__name__
        events = import_stubs(monkeypatch, m, root, fault)
        try:
            result = m.restore(SimpleNamespace(backup=args.backup, root=root))
            result.pop("root")
            result.pop("elapsed_seconds")
        except m.LocalError as error:
            result = {"error": str(error)}
        cfg = m.read_json(root / "local.json") if root.exists() else None
        results.append((result, cfg, events))
        assert not (root / "upgrade-receipt.json").exists()
    assert results[0] == results[1]
    assert {p.name: p.read_bytes() for p in args.backup.iterdir()} == before


def test_shared_old_restore_body_ast_is_exactly_equivalent():
    old_tree = ast.parse((HERE / "reviewer-baseline-local_mvp.py").read_text())
    new_tree = ast.parse((REPO / "scripts/local_mvp.py").read_text())
    old = {n.name: n for n in old_tree.body if isinstance(n, ast.FunctionDef)}
    new = {n.name: n for n in new_tree.body if isinstance(n, ast.FunctionDef)}
    old_body = copy.deepcopy(old["restore"].body)
    required = next(n for n in old_body if isinstance(n, ast.Assign) and
                    isinstance(n.targets[0], ast.Name) and n.targets[0].id == "required")
    old_body.remove(required)

    class OldNames(ast.NodeTransformer):
        def visit_Name(self, n):
            return ast.Name(id="BACKUP_KEYS", ctx=ast.Load()) if n.id == "required" else n

    class SameVersion(ast.NodeTransformer):
        def visit_If(self, n):
            names = {v.id for v in ast.walk(n.test) if isinstance(v, ast.Name)}
            if names & {"approved_artifacts", "upgrade_receipt"}:
                return None
            return self.generic_visit(n)

        def visit_IfExp(self, n):
            names = {v.id for v in ast.walk(n.test) if isinstance(v, ast.Name)}
            return n.orelse if "upgrade_receipt" in names else self.generic_visit(n)

    stitched = copy.deepcopy(new["restore"].body[:-1] + new["restore_verified"].body[1:])
    left = OldNames().visit(ast.Module(body=old_body, type_ignores=[]))
    right = SameVersion().visit(ast.Module(body=stitched, type_ignores=[]))
    assert ast.dump(left, include_attributes=False) == ast.dump(right, include_attributes=False)
    for name in ("verify_restored", "inventory", "verify_migrations", "artifact_state", "create_root"):
        assert ast.dump(old[name]) == ast.dump(new[name])
    old_json = copy.deepcopy(old["read_json"])
    new_json = copy.deepcopy(new["parse_json"])
    old_json.name = new_json.name = "json_parser"
    new_json.args = copy.deepcopy(old_json.args)
    new_json.body[-1].value.args[0] = ast.Call(func=ast.Name(id="read_private", ctx=ast.Load()),
                                             args=[ast.Name(id="path", ctx=ast.Load())], keywords=[])
    assert ast.dump(old_json) == ast.dump(new_json)
