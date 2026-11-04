"""Command-line entry point for the offline idle Worker."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from pydantic import ValidationError
from vka_core.config import Settings, load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline idle Worker (no queue configured)")
    parser.add_argument("--once", action="store_true", help="Perform one empty poll and exit")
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

    def request_stop(signum: int, frame: object) -> None:
        stop.set()

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, request_stop)
        logger.info("started mode=offline queue=not_configured")
        while not stop.is_set():
            logger.info("idle: empty poll; queue=not_configured; no tasks processed")
            if args.once:
                break
            stop.wait(settings.worker_poll_interval_seconds)
        logger.info("stopped gracefully")
        return 0
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


if __name__ == "__main__":
    raise SystemExit(main())
