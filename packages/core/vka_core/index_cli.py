"""Explicit local index activation and bounded reader-lease commands."""

import argparse
import sys
from pathlib import Path
from uuid import UUID

from vka_core.config import load_settings
from vka_core.retrieval_eval import read_json
from vka_core.vector_cli import write_new
from vka_core.vector_store import MAX_CHUNKS, _digest, _identifier, _vector


def _repository(dsn):
    # Keep help/argument validation independent of repository initialization.
    from vka_core.index_lifecycle import IndexRepository

    return IndexRepository(dsn)


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        self.exit(2, "Index command failed: invalid arguments.\n")


def _uuid(value):
    return str(UUID(value))


def _bounded_int(minimum, maximum=None):
    def parse(value):
        number = int(value)
        if number < minimum or (maximum is not None and number > maximum):
            raise ValueError("integer outside allowed range")
        return number

    return parse


def _arguments(argv):
    parser = _Parser(prog="vka-index", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    activate = sub.add_parser("activate")
    activate.add_argument("--generation-id", required=True, type=_uuid)
    activate.add_argument("--expected-index-revision", required=True, type=_bounded_int(0))
    acquire = sub.add_parser("acquire")
    renew = sub.add_parser("renew")
    release = sub.add_parser("release")
    search = sub.add_parser("search")
    search.add_argument("--vector-file", required=True, type=Path)
    search.add_argument("--k", type=_bounded_int(1, 50), default=5)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("--chunk-ids", required=True, nargs="+", type=_digest)
    for cmd in (status, activate, acquire, renew, release, search, resolve):
        cmd.add_argument("--owner-id", required=True, type=_identifier)
        cmd.add_argument("--scope-id", required=True, type=_identifier)
        cmd.add_argument("--output", required=True, type=Path)
    for cmd in (activate, acquire, search, resolve):
        cmd.add_argument("--profile-id", required=True, type=_identifier)
    for cmd in (acquire, renew):
        cmd.add_argument("--ttl-seconds", type=_bounded_int(1, 60), default=30)
    for cmd in (renew, release, search, resolve):
        cmd.add_argument("--lease-token", required=True, type=_uuid)
    return parser.parse_args(argv)


def _committed_error(command):
    recovery = {
        "activate": (
            "Retry activate with the same expected revision, generation and profile "
            "and a new output path."
        ),
        "acquire": (
            "Acquire is not idempotent: the unrecorded lease consumes capacity. "
            "Wait for it to expire (at most 60 seconds), then acquire again subject "
            "to capacity; do not blindly retry."
        ),
        "renew": (
            "Retry renew with the same lease token and a new output path only while "
            "the lease remains valid; an expired lease cannot be revived."
        ),
        "release": (
            "Retry release with the same lease token and a new output path; "
            "a repeated release may return false."
        ),
    }
    print(
        "Index write committed; receipt unavailable. "
        + recovery[command]
        + " Do not assume rollback.",
        file=sys.stderr,
    )


def main(argv=None) -> int:
    args = _arguments(argv)
    committed = False
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("output already exists")
        if args.command == "resolve" and len(args.chunk_ids) > MAX_CHUNKS:
            raise ValueError("chunk ID batch exceeds limit")
        vector = None
        if args.command == "search":
            value, _ = read_json(args.vector_file)
            vector = _vector(value)
        settings = load_settings()
        if settings.database_url is None:
            raise ValueError("explicit database connection required")
        repo = _repository(settings.database_url.get_secret_value())
        context = (args.owner_id, args.scope_id)
        if args.command == "status":
            result = repo.status(*context)
        elif args.command == "activate":
            result = repo.activate(
                *context,
                args.generation_id,
                args.profile_id,
                args.expected_index_revision,
            )
            committed = True
        elif args.command == "acquire":
            result = repo.acquire(*context, args.profile_id, args.ttl_seconds)
            committed = True
        elif args.command == "renew":
            result = repo.renew(*context, args.lease_token, args.ttl_seconds)
            committed = True
        elif args.command == "release":
            result = {"released": repo.release(*context, args.lease_token)}
            committed = True
        elif args.command == "search":
            result = repo.search_leased(*context, args.lease_token, args.profile_id, vector, args.k)
        else:
            result = repo.resolve_leased(
                *context, args.lease_token, args.profile_id, args.chunk_ids
            )
        write_new(args.output, result)
    except Exception:
        if committed:
            _committed_error(args.command)
            return 3
        print("Index operation failed; check input, configuration and migration.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
