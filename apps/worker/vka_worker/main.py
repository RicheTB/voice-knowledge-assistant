"""Command-line entry point for the offline idle Worker."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from uuid import uuid4

import psycopg
from pydantic import ValidationError
from vka_core.config import Settings, load_settings
from vka_core.queue import QueueError, QueueRepository


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline idle Worker (no queue configured)")
    parser.add_argument("--once", action="store_true", help="Perform one empty poll and exit")
    parser.add_argument("--queue", action="store_true", help="Process only PostgreSQL noop tasks")
    args = parser.parse_args(argv)
    try:
        settings: Settings = load_settings()
    except ValidationError as exc:
        # Never render the exception, input, message or context: these can contain secrets.
        allowed_fields = {"worker_poll_interval_seconds", "log_level", "app_env"}
        fields = sorted(
            {
                str(error["loc"][0])
                if error["loc"] and error["loc"][0] in allowed_fields
                else "configuration"
                for error in exc.errors(
                    include_input=False, include_context=False, include_url=False
                )
            }
        )
        print(
            f"Invalid configuration: fields={','.join(fields)}; type=ValidationError",
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError):
        print("Invalid configuration: type=ConfigurationLoadError", file=sys.stderr)
        return 2

    logger = logging.getLogger("vka_worker")
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s vka_worker %(message)s"))
    logger.addHandler(handler)
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(settings.log_level)
    logger.propagate = False
    stop = threading.Event()
    previous_handlers = {}
    repo = None
    worker_id = str(uuid4())
    if args.queue:
        if settings.database_url is None:
            print("VKA_DATABASE_URL is required for queue mode.", file=sys.stderr)
            logger.removeHandler(handler)
            handler.close()
            logger.setLevel(previous_level)
            logger.propagate = previous_propagate
            return 2
        try:
            repo = QueueRepository(settings.database_url.get_secret_value())
        except (QueueError, ValueError):
            print("Invalid database configuration.", file=sys.stderr)
            logger.removeHandler(handler)
            handler.close()
            logger.setLevel(previous_level)
            logger.propagate = previous_propagate
            return 2

    def request_stop(signum: int, frame: object) -> None:
        stop.set()

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, request_stop)
        logger.info("started mode=%s", "noop_queue" if repo else "offline queue=not_configured")
        while not stop.is_set():
            if repo is None:
                logger.info("idle: empty poll; queue=not_configured; no tasks processed")
            else:
                repo.recover_expired()
                if stop.is_set():
                    break
                task = repo.claim(worker_id)
                if task is not None:
                    # No external or long-running work. All future handlers require a new gate.
                    if stop.is_set():
                        break  # Leave lease for bounded recovery; do not forge success.
                    if repo.complete(task["id"], task["lease_token"]):
                        logger.info("noop completed task_id=%s", task["id"])
                    else:
                        logger.warning("noop completion rejected by current lease/state")
            if args.once:
                break
            stop.wait(settings.worker_poll_interval_seconds)
        logger.info("stopped gracefully")
        return 0
    except (QueueError, psycopg.Error, ValueError):
        logger.error("Queue operation failed; stopping without dispatch or DSN output")
        return 2
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


if __name__ == "__main__":
    raise SystemExit(main())
