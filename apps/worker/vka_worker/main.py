"""Explicit offline, noop queue, and supervised local import Worker modes."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path
from uuid import uuid4

import psycopg
from pydantic import ValidationError
from vka_core.config import Settings, load_settings
from vka_core.queue import QueueError, QueueRepository
from vka_core.vector_store import VectorError


def _poll_imports(repo, args, worker_id, stop, logger) -> int:
    # Keep both the import repository and encoder lazy: offline/noop and an empty
    # import queue require neither model assets nor optional embedding packages.
    repo.recover_imports()
    if stop.is_set():
        return 0
    task = repo.claim_import(worker_id)
    if task is None or stop.is_set():
        return 0
    task_id, token = task["id"], task["lease_token"]
    payload = repo.payload(task_id, token)
    if stop.is_set():
        return 0

    from vka_core.local_encoding import EncodingError, encode_vectors

    try:
        texts = [chunk["text"] for doc in payload["documents"] for chunk in doc["chunks"]]
        vectors = encode_vectors(
            texts,
            args.model_root,
            args.assets,
            lambda: repo.heartbeat(task_id, token),
            stop,
        )
    except EncodingError as exc:
        logger.error("Import encoding failed code=%s", exc.code)
        if (
            exc.code in {"encoding_failed", "resource_limit", "monitor_failed"}
            and not stop.is_set()
        ):
            repo.fail_import(task_id, token, exc.code)
        return 2
    if stop.is_set():
        logger.error("Import encoding failed code=stopped")
        return 2
    if not repo.heartbeat(task_id, token):
        logger.error("Import encoding failed code=lease_lost")
        return 2
    if stop.is_set():
        logger.error("Import encoding failed code=stopped")
        return 2
    # No background renewal survives encode_vectors. publish owns the final
    # short transaction's fencing. Never complete a noop or retry an unknown commit.
    try:
        repo.publish(task_id, token, vectors, stop=stop)
    except VectorError:
        # A bound index operation raises inside publish's outer transaction, so
        # this is a known rollback. QueueError/commit uncertainty is not handled
        # here and must never be converted into a blind failure write or retry.
        logger.error("Import publication failed code=index_failed")
        repo.fail_import(task_id, token, "index_failed")
        return 2
    logger.info("Import published.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Worker; database modes require explicit opt-in")
    parser.add_argument("--once", action="store_true", help="Perform one empty poll and exit")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--queue", action="store_true", help="Process only PostgreSQL noop tasks")
    modes.add_argument("--imports", action="store_true", help="Process local TXT import tasks")
    modes.add_argument(
        "--sources", action="store_true", help="Collect bounded uploaded/URL sources"
    )
    parser.add_argument("--model-root", type=Path, help="Explicit local BGE-M3 asset directory")
    parser.add_argument("--assets", type=Path, help="Explicit pinned BGE-M3 asset manifest")
    args = parser.parse_args(argv)
    if args.imports and (args.model_root is None or args.assets is None):
        print("Import mode requires --model-root and --assets.", file=sys.stderr)
        return 2
    if not args.imports and (args.model_root is not None or args.assets is not None):
        print("Model arguments require --imports.", file=sys.stderr)
        return 2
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
    import_errors = ()
    worker_id = str(uuid4())
    if args.queue or args.imports or args.sources:
        if settings.database_url is None:
            mode = "source" if args.sources else "import" if args.imports else "queue"
            print(f"VKA_DATABASE_URL is required for {mode} mode.", file=sys.stderr)
            logger.removeHandler(handler)
            handler.close()
            logger.setLevel(previous_level)
            logger.propagate = previous_propagate
            return 2
        try:
            if args.sources:
                from vka_core.source_jobs import SourceRepository

                repo = SourceRepository(settings.database_url.get_secret_value())
            elif args.imports:
                from vka_core.import_jobs import ImportJobError, ImportRepository

                import_errors = (ImportJobError,)
                repo = ImportRepository(settings.database_url.get_secret_value())
            else:
                repo = QueueRepository(settings.database_url.get_secret_value())
        except (QueueError, VectorError, ValueError, ImportError, *import_errors):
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
        mode = (
            "sources"
            if args.sources
            else "imports"
            if args.imports
            else "noop_queue"
            if repo
            else "offline queue=not_configured"
        )
        logger.info("started mode=%s", mode)
        while not stop.is_set():
            if repo is None:
                logger.info("idle: empty poll; queue=not_configured; no tasks processed")
            elif args.sources:
                from vka_core.source_worker import poll_sources

                if poll_sources(repo, worker_id, stop, logger) != 0:
                    return 2
            elif args.imports:
                if _poll_imports(repo, args, worker_id, stop, logger) != 0:
                    return 2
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
    except (QueueError, VectorError, psycopg.Error, ValueError, *import_errors):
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
