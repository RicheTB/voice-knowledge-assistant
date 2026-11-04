"""Explicit local TXT batch submission and bounded job receipts."""

import argparse
import sys
from pathlib import Path
from uuid import UUID

from vka_core.config import load_settings
from vka_core.import_jobs import ImportRepository, load_documents
from vka_core.retrieval_eval import read_json
from vka_core.vector_cli import write_new
from vka_core.vector_store import _identifier


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.exit(2, "Import command failed: invalid arguments.\n")


def main(argv=None):
    parser = _Parser(prog="vka-import-jobs", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    migrate = sub.add_parser("migrate")
    submit = sub.add_parser("submit")
    submit.add_argument("--manifest", required=True, type=Path)
    submit.add_argument("--key", required=True, type=_identifier)
    get = sub.add_parser("get")
    cancel = sub.add_parser("cancel")
    target = get.add_mutually_exclusive_group(required=True)
    target.add_argument("--task-id", type=UUID)
    target.add_argument("--key", type=_identifier)
    cancel.add_argument("--task-id", required=True, type=UUID)
    for command in (submit, get, cancel):
        command.add_argument("--owner-id", required=True, type=_identifier)
        command.add_argument("--scope-id", required=True, type=_identifier)
    for command in (migrate, submit, get, cancel):
        command.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    committed = False
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("output exists")
        documents = None
        if args.command == "submit":
            value, _ = read_json(args.manifest)
            if not isinstance(value, dict) or set(value) != {"documents"}:
                raise ValueError("invalid manifest")
            documents = load_documents(value["documents"])
        settings = load_settings()
        if settings.database_url is None:
            raise ValueError("explicit database required")
        repo = ImportRepository(settings.database_url.get_secret_value())
        if args.command == "migrate":
            repo.migrate()
            result = {"migrated": True}
        elif args.command == "submit":
            result = repo.submit(args.owner_id, args.scope_id, documents, args.key)
        elif args.command == "get":
            job = (
                repo.get_import_by_key(args.owner_id, args.scope_id, args.key)
                if args.key is not None
                else repo.get_import(args.owner_id, args.scope_id, args.task_id)
            )
            result = {"job": job}
        else:
            result = {"cancelled": repo.cancel_import(args.owner_id, args.scope_id, args.task_id)}
        committed = args.command != "get"
        write_new(args.output, result)
    except Exception:
        if committed:
            print(
                "Import write committed; receipt unavailable. "
                "Recover with get and the original owner/scope/key or a known task ID; "
                "migrate/cancel may be repeated. Use a new output path. Do not assume rollback.",
                file=sys.stderr,
            )
            return 3
        print(
            "Import operation failed; check input, configuration and migration. "
            "If a database call failed, its commit outcome may be unknown; recover by key/task ID.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
