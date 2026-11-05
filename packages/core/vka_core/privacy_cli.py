"""Explicit content purge and offline restore replay. Never unlocks restored service."""

import argparse
import json
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

from vka_core.config import load_settings
from vka_core.privacy import PrivacyRepository


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Privacy command failed: invalid arguments.\n")


def _absolute(path):
    if not path.is_absolute() or ".." in path.parts or not path.name:
        raise ValueError("explicit absolute regular path required")
    return path


@contextmanager
def _parent(path):
    """Walk from root with directory FDs; never follow ancestor symlinks."""
    path = _absolute(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for name in path.parts[1:-1]:
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, path.name
    finally:
        os.close(fd)


def _new_output(parent, name):
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError("new output path required")


def _write(path, value, *, parent=None):
    if parent is None:
        with _parent(path) as (opened, _):
            return _write(path, value, parent=opened)
    fd = os.open(
        path.name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
        dir_fd=parent,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate manifest key")
        value[key] = item
    return value


def _manifest(path):
    with _parent(path) as (parent, name):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 1 <= info.st_size <= 16384:
            raise ValueError("invalid manifest file")
        raw = file.read(16385)
        after = os.fstat(file.fileno())
        if (
            len(raw) > 16384
            or after.st_nlink != 1
            or (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            != (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        ):
            raise ValueError("manifest exceeds limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)


def main(argv=None):
    parser = _Parser(prog="vka-privacy", description=__doc__, allow_abbrev=False)
    parser.add_argument("--no-env-file", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    migrate = sub.add_parser("migrate", allow_abbrev=False)
    commands = {
        name: sub.add_parser(name, allow_abbrev=False)
        for name in ("preview", "purge", "get", "export", "replay")
    }
    for command in commands.values():
        command.add_argument("--owner-id", required=True)
    for name in ("preview", "purge", "get", "export"):
        commands[name].add_argument("--topic-id", required=True)
    for command in [migrate, *commands.values()]:
        command.add_argument("--output", required=True, type=Path)
    for name in ("purge", "get"):
        commands[name].add_argument("--key", required=True)
    commands["purge"].add_argument("--expected-sha256", required=True)
    commands["purge"].add_argument("--confirm-topic-id", required=True)
    commands["purge"].add_argument("--acknowledge-backups", action="store_true", required=True)
    commands["replay"].add_argument("--manifest", required=True, type=Path)
    commands["replay"].add_argument("--confirm-instance-id", required=True)
    commands["replay"].add_argument("--confirm-topic-id", required=True)
    commands["replay"].add_argument(
        "--acknowledge-stopped-restore", action="store_true", required=True
    )
    args = parser.parse_args(argv)
    committed = False
    try:
        output = _absolute(args.output)
        with _parent(output) as (parent, name):
            _new_output(parent, name)
            settings = load_settings(env_file=None) if args.no_env_file else load_settings()
            if settings.database_url is None:
                raise ValueError("explicit database required")
            repo = PrivacyRepository(settings.database_url.get_secret_value())
            if args.command == "migrate":
                repo.migrate()
                result = {"migrated": True}
            elif args.command == "preview":
                result = repo.preview(args.owner_id, args.topic_id)
            elif args.command == "purge":
                result = repo.purge(
                    args.owner_id,
                    args.topic_id,
                    args.key,
                    args.expected_sha256,
                    args.confirm_topic_id,
                    args.acknowledge_backups,
                )
            elif args.command == "get":
                result = repo.get_purge(args.owner_id, args.topic_id, args.key)
            elif args.command == "export":
                result = repo.manifest(args.owner_id, args.topic_id)
            else:
                result = repo.replay(
                    args.owner_id,
                    _manifest(args.manifest),
                    args.confirm_instance_id,
                    args.confirm_topic_id,
                    args.acknowledge_stopped_restore,
                )
            committed = args.command in ("purge", "replay", "migrate")
            _write(output, result, parent=parent)
    except Exception:
        print(
            "Privacy operation "
            + ("committed but output failed. " if committed else "failed. ")
            + "If a database call failed, outcome may be unknown. Recover by original topic/key "
            "to a new output path; do not reopen service or assume rollback. "
            "External backups still require cleanup.",
            file=sys.stderr,
        )
        return 3 if committed else 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
