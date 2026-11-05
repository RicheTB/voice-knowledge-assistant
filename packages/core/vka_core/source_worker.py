"""One sequential collection run, then atomic handoff to the existing index worker."""

import time
from datetime import UTC, datetime

from vka_core.fetch_supervisor import FetchProcessError, fetch_supervised
from vka_core.source_jobs import FAILURES, SourceJobError
from vka_core.source_supervisor import SourceProcessError, parse_source


def poll_sources(repo, worker_id, stop, logger):
    repo.recover_sources()
    if stop.is_set():
        return 0
    task = repo.claim_source(worker_id)
    if task is None or stop.is_set():
        return 0
    task_id, token = task["id"], task["lease_token"]
    rejected = []

    def heartbeat():
        return repo.heartbeat(task_id, token)

    def admit(uri):
        try:
            return repo.admit_request(task_id, token, uri, stop=stop)
        except SourceJobError as exc:
            rejected.append(exc.code)
            raise

    try:
        before_payload = time.monotonic()
        payload = repo.payload(task_id, token)
        # Starting before the database call is conservative: DB/IPC time consumes
        # this allowance instead of extending the durable run deadline.
        deadline = before_payload + payload["remaining_seconds"]

        def wall():
            if stop.is_set():
                raise SourceJobError("stopped")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SourceJobError("resource_limit")
            return min(60.0, remaining)

        for entry in payload["entries"]:
            if entry["kind"] == "url":
                fetched = fetch_supervised(
                    entry["url"],
                    allowed_hosts=payload["allowed_hosts"],
                    on_attempt=admit,
                    heartbeat=heartbeat,
                    stop=stop,
                    wall_seconds=wall(),
                )
            else:
                fetched = dict(
                    raw=entry["raw"],
                    media_type=entry["media_type"],
                    original_uri="upload:" + entry["source_id"],
                    resolved_uri="upload:" + entry["source_id"],
                    fetched_at=datetime.now(UTC).isoformat(),
                )
            parsed = parse_source(
                fetched["raw"], fetched["media_type"], heartbeat, stop, wall_seconds=wall()
            )
            wall()
            repo.store_result(
                task_id,
                token,
                entry["source_id"],
                fetched["raw"],
                parsed,
                original_uri=fetched["original_uri"],
                resolved_uri=fetched["resolved_uri"],
                fetched_at=fetched["fetched_at"],
                stop=stop,
            )
        wall()
        receipt = repo.prepare_index(task_id, token, stop=stop)
    except (SourceJobError, SourceProcessError, FetchProcessError) as exc:
        code = rejected[-1] if rejected else exc.code
        logger.error("Source collection failed code=%s", code)
        if code in FAILURES and not stop.is_set():
            repo.fail_source(task_id, token, code)
        # No blind redispatch after lease loss or an uncertain DB commit.
        return 2
    if receipt["phase"] == "no_new_information":
        logger.info("Source collection stopped: specified content unchanged.")
    else:
        logger.info("Source collection prepared an index task.")
    return 0
