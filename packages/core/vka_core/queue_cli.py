"""Explicit local noop queue administration. No research/provider dispatch exists."""

import argparse
import json
import sys
from uuid import UUID

import psycopg

from vka_core.config import load_settings
from vka_core.queue import QueueError, QueueRepository


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local noop queue (no business tasks)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "migrate", help="Explicitly apply additive migrations to the configured database"
    )
    enqueue = sub.add_parser("enqueue", help="Enqueue only a no-op task")
    enqueue.add_argument("--key", required=True)
    for name in ("get", "cancel", "events"):
        command = sub.add_parser(name)
        command.add_argument("task_id", type=UUID)
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        if settings.database_url is None:
            print("VKA_DATABASE_URL is required for explicit queue commands.", file=sys.stderr)
            return 2
        repo = QueueRepository(settings.database_url.get_secret_value())
        if args.command == "migrate":
            repo.migrate()
            result = {"schema": "ready", "scope": "noop_queue"}
        elif args.command == "enqueue":
            result = repo.enqueue(args.key)
        elif args.command == "get":
            result = repo.get(args.task_id)
            if result is None:
                print("Task not found.", file=sys.stderr)
                return 3
        elif args.command == "cancel":
            result = {"cancelled": repo.cancel(args.task_id)}
        else:
            result = repo.events(args.task_id)
    except (QueueError, psycopg.Error, OSError, ValueError):
        print(
            "Queue operation failed; check configuration, database and migration.", file=sys.stderr
        )
        return 2
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
