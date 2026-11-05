"""Explicit retained synthetic workspace; only a clean stop permits the next run."""

import importlib.util
import os
import re
import secrets
import stat
import sys
from contextlib import contextmanager
from importlib.metadata import distributions, version
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

SPEC = importlib.util.spec_from_file_location(
    "trial_local_operator", Path(__file__).with_name("local_mvp.py")
)
local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local)
PG_BIN = Path("/opt/homebrew/opt/postgresql@17/bin")
STATE_KEYS = {"format", "mode", "uid", "root", "state", "system_id", "pg_config", "binding", "web"}


def web_hash(root):
    root = local.absolute(root)
    result, count, total = {}, 0, 0
    for path in sorted(root.rglob("*")):
        local.absolute(path)
        info = path.lstat()
        count += 1
        if count > 1024 or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            local.fail("trial_web_invalid")
        if stat.S_ISREG(info.st_mode):
            item = local.public_hash(path, 16 * 1024**2)
            result[path.relative_to(root).as_posix()] = item
            total += item["bytes"]
            if len(result) > 512 or total > 64 * 1024**2:
                local.fail("trial_web_limit")
    if "index.html" not in result:
        local.fail("trial_web_missing")
    return result


def binding(web_source):
    repo = Path(__file__).resolve().parents[1]
    installed = {}
    for dist in distributions():
        name = re.sub(r"[-_.]+", "-", dist.metadata["Name"].lower())
        if name in installed and installed[name] != dist.version:
            local.fail("trial_conflicting_dependencies")
        installed[name] = dist.version
    paths = [
        "scripts/chat_fixture.py",
        "scripts/trial_support.py",
        "scripts/trial_workspace.py",
        "scripts/local_mvp.py",
        "scripts/try_mvp.py",
        "pyproject.toml",
        "uv.lock",
    ]
    return {
        "version": version("voice-knowledge-assistant"),
        "python": sys.version.split()[0],
        "installed": installed,
        "resources": local.resources(),
        "scripts": {p: local.public_hash(repo / p) for p in paths},
        "web_source": web_hash(web_source),
        "pg_bin": str(PG_BIN.resolve(strict=True)),
    }


def replace_private(root, name, value, *, text=False):
    """Only constant owned runtime filenames, atomically replaced without following links."""
    if name not in {"trial.json", "control.json", "api-token"}:
        local.fail("trial_runtime_file_denied")
    path = root / name
    if path.exists() or path.is_symlink():
        local.private(path)
        if path.stat().st_nlink != 1:
            local.fail("trial_runtime_link_denied")
    temp = root / (".trial-" + uuid4().hex)
    if text:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
    else:
        local.write_new(temp, value)
    os.replace(temp, path)


def read_state(root, expected):
    local.private(root, directory=True)
    state = local.read_json(root / "trial.json")
    if (
        not isinstance(state, dict)
        or set(state) != STATE_KEYS
        or type(state["format"]) is not int
        or state["format"] != 1
        or state["mode"] != "synthetic_persistent"
        or type(state["uid"]) is not int
        or state["uid"] != os.getuid()
        or state["root"] != str(root)
        or not isinstance(state["system_id"], str)
        or not state["system_id"].isdigit()
        or state["system_id"] == "0"
    ):
        local.fail("trial_workspace_identity_invalid")
    if state["state"] != "stopped":
        local.fail("trial_workspace_not_cleanly_stopped")
    if state["binding"] != expected:
        local.fail("trial_workspace_version_changed")
    if state["web"] != web_hash(root / "web"):
        local.fail("trial_workspace_web_changed")
    for name in ("control.json", "api-token"):
        local.private(root / name)
        if (root / name).stat().st_nlink != 1:
            local.fail("trial_runtime_link_denied")
    return state


def create_database(root):
    for name in ("socket",):
        (root / name).mkdir(mode=0o700)
    pg_bin = PG_BIN.resolve(strict=True)
    if b" 17." not in local.run_command([str(pg_bin / "postgres"), "--version"]):
        local.fail("postgres_17_required")
    local.run_command(
        [
            str(pg_bin / "initdb"),
            "-D",
            str(root / "pgdata"),
            "-U",
            "vka_local",
            "-A",
            "trust",
            "--no-locale",
            "-E",
            "UTF8",
        ],
        timeout=90,
    )
    with (root / "pgdata/postgresql.conf").open("a") as stream:
        stream.write(f"\nlisten_addresses=''\nunix_socket_directories='{root / 'socket'}'\n")
        stream.write("unix_socket_permissions=0700\nmax_connections=30\n")
    fd = os.open(root / "postgres.log", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)


@contextmanager
def workspace(root, web_source, *, create, prepare_web):
    """Own lock and PG lifetime; any exception preserves a non-resumable state."""
    root = local.absolute(root)
    if not root.parent.is_dir() or len(os.fsencode(root / "socket/.s.PGSQL.5432")) > 100:
        local.fail("trial_root_parent_or_socket_path_invalid")
    expected = binding(web_source)
    if create:
        root.mkdir(mode=0o700)  # Exclusive: never adopt an existing directory.
    with local.locked(root):
        if create:
            state = dict(
                format=1,
                mode="synthetic_persistent",
                uid=os.getuid(),
                root=str(root),
                state="initializing",
                system_id="0",
                pg_config={},
                binding=expected,
                web={},
            )
            local.write_new(root / "trial.json", state)
            prepare_web(web_source, root / "web", persistent=True)
            state["web"] = web_hash(root / "web")
            create_database(root)
            state["pg_config"] = local.pg_configuration(root)
        else:
            state = read_state(root, expected)
        # Leave running on failed start, failed shutdown, EOF or any application error.
        state["state"] = "running"
        replace_private(root, "trial.json", state)
        c = dict(
            root=str(root),
            pg_bin=expected["pg_bin"],
            system_id=state["system_id"],
            pg_config=state["pg_config"],
        )
        with local.database(c, verify=not create) as system_id:
            if create:
                from vka_core.privacy import PrivacyRepository

                PrivacyRepository(local.dsn(root)).migrate()
            with local.connect(root) as conn:
                local.verify_migrations(conn)
            state["system_id"] = system_id
            replace_private(root, "trial.json", state)
            token = secrets.token_urlsafe(32)
            replace_private(root, "api-token", token + "\n", text=True)
            yield SimpleNamespace(
                root=root, fresh=create, dsn=local.dsn(root), web_dist=root / "web", token=token
            )
        # PG has stopped successfully. Bind again before granting a future resume.
        if binding(web_source) != expected or web_hash(root / "web") != state["web"]:
            local.fail("trial_runtime_changed_during_run")
        state["state"] = "stopped"
        replace_private(root, "trial.json", state)
