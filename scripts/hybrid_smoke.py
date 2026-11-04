"""Real hybrid HTTP/cache smoke, called only by the owned PG integration harness.

Uses three synthetic TXT uploads and the explicitly supplied local model. The
encoder outage probe deletes ONLY a fresh manifest copy, never weights or the
original manifest. Reports contain static check names, timing and public metadata.
"""

import hashlib
import os
import secrets
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from http_import_smoke import PATH, local_api, prepare  # noqa: F401
from import_smoke import TEXTS, _run_worker, require
from redis_scratch import owned_redis
from vka_core.embedding_eval import ASSETS_SHA256, PROFILE
from vka_core.index_lifecycle import IndexRepository

SEARCH = "/v1/topics/http-topic/search"
RESOLVE = "/v1/topics/http-topic/evidence/resolve"
QUERY = "资料和向量使用什么数据库保存，导入成功如何保证一致性？"


@contextmanager
def _step(report, name):
    row = {"name": name, "status": "failed"}
    report["steps"].append(row)
    started = time.monotonic()
    try:
        yield row
        row["status"] = "passed"
    except Exception:
        report["stage"] = name
        raise
    finally:
        row["wall_seconds"] = round(time.monotonic() - started, 6)


def _manifest_copy(path, raw):
    # Exclusive creation ensures every unlink/restore targets only our own copy.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)


def _query(client, report, name, *, query=QUERY, status=200, expected=None):
    with _step(report, name) as row:
        response = client.post(SEARCH, json={"query": query, "k": 3})
        row["http_status"] = response.status_code
        require(response.status_code == status)
        require(response.headers["cache-control"] == "no-store")
        result = response.json()
        if status == 200:
            require(result["result_kind"] == "evidence_candidates")
            require(result["retrieval_mode"] == "hybrid")
            require(all(0 < hit["score"] <= 1 for hit in result["evidence"]))
            row["evidence_count"] = len(result["evidence"])
        else:
            require(result == {"error": {"code": "encoding_unavailable"}})
        if expected is not None:
            require(result == expected)
        return result


def _resolve_body(result):
    return {
        "snapshot": {
            key: value for key, value in result["snapshot"].items() if key != "profile_id"
        },
        "chunk_ids": [row["chunk_id"] for row in result["evidence"]],
    }


def after_restart(dsn, state, model_root, assets, restart):
    """Verify actual workers/HTTP/Redis; never invoke this during offline checks."""
    report = {
        "schema_version": 1,
        "status": "failed",
        "transport": "actual_loopback_http",
        "corpus": "three_synthetic_txt",
        "profile_id": PROFILE,
        "assets_sha256": ASSETS_SHA256,
        "retrieval_mode": "hybrid",
        "model_approval": False,
        "steps": [],
        "limitation": "synthetic candidate smoke only; unanswerable gate remains FAIL",
    }
    started = time.monotonic()
    try:
        with ExitStack() as resources, ExitStack() as apis:
            with _step(report, "owned_manifest_copy"):
                directory = resources.enter_context(
                    tempfile.TemporaryDirectory(prefix="vka-hybrid-smoke-", dir="/private/tmp")
                )
                root = Path(directory)
                root.chmod(0o700)
                # The pinned small manifest is read once; weights remain read-only.
                with Path(assets).open("rb") as handle:
                    raw = handle.read(1024**2 + 1)
                require(len(raw) <= 1024**2 and hashlib.sha256(raw).hexdigest() == ASSETS_SHA256)
                manifest = root / "assets.json"
                _manifest_copy(manifest, raw)
            with _step(report, "owned_redis_start"):
                redis = resources.enter_context(owned_redis())
            token = secrets.token_urlsafe(32)
            api_kwargs = dict(
                model_root=model_root,
                assets=manifest,
                mode="hybrid",
                cache_socket=redis.socket_path,
                token=token,
            )
            with _step(report, "api_start"):
                client = apis.enter_context(local_api(dsn, **api_kwargs))
            index = IndexRepository(dsn)
            task_path = PATH + "/" + state["task"]["task_id"]
            with _step(report, "queued_upload_survived_initial_pg_restart"):
                response = client.get(task_path)
                require(response.status_code == 200 and response.json()["job"]["state"] == "queued")
            with _step(report, "unauthorized_rejected") as row:
                response = client.post(
                    SEARCH, json={"query": QUERY}, headers={"Authorization": "bad"}
                )
                row["http_status"] = response.status_code
                require(response.status_code == 401)
            with _step(report, "no_active_conflict") as row:
                response = client.post(SEARCH, json={"query": QUERY})
                row["http_status"] = response.status_code
                require(response.status_code == 409)
            with _step(report, "real_worker_three_txt"):
                resource = _run_worker(dsn, model_root, manifest)
                job = client.get(task_path).json()["job"]
                require(job["state"] == "succeeded" and job["result_current"])
                require(resource["sampled_worker_tree_peak_rss_bytes"] <= 4 * 1024**3)
                report["worker"] = resource

            cold = _query(client, report, "cold_hybrid_query")
            with _step(report, "three_current_synthetic_sources"):
                require(len(cold["evidence"]) == 3)
                require({hit["source_id"] for hit in cold["evidence"]} == set(TEXTS))
                require(all(hit["text"] == TEXTS[hit["source_id"]] for hit in cold["evidence"]))
                require(cold["evidence"][0]["source_id"] == "postgres")
                require(index.status("http-owner", "http-topic")["live_leases"] == 0)
                body = _resolve_body(cold)
            with _step(report, "http_resolve_current_snapshot") as row:
                response = client.post(RESOLVE, json=body)
                row["http_status"] = response.status_code
                require(response.status_code == 200)
                resolved = response.json()
                require(resolved["missing_chunk_ids"] == [])
                require(
                    [hit["text"] for hit in resolved["evidence"]]
                    == [hit["text"] for hit in cold["evidence"]]
                )
            with _step(report, "remove_owned_manifest_only"):
                manifest.unlink()
            _query(client, report, "hot_query_skips_unavailable_encoder", expected=cold)
            _query(
                client,
                report,
                "different_query_requires_encoder",
                query=QUERY + "缓存探针",
                status=503,
            )
            with _step(report, "restore_owned_manifest"):
                _manifest_copy(manifest, raw)
            with _step(report, "owned_redis_stop"):
                redis.stop()
            _query(client, report, "redis_down_falls_back_to_encoder", expected=cold)
            with _step(report, "owned_redis_restart_empty"):
                redis.start()
                manifest.unlink()
            _query(client, report, "empty_redis_requires_encoder", status=503)
            with _step(report, "restore_manifest_for_cache_reload"):
                _manifest_copy(manifest, raw)
            _query(client, report, "restarted_redis_cold_reload", expected=cold)
            with _step(report, "remove_manifest_for_reloaded_hit"):
                manifest.unlink()
            _query(client, report, "reloaded_cache_skips_encoder", expected=cold)

            with _step(report, "api_stop"):
                apis.close()
            with _step(report, "api_restart_same_token"):
                client = apis.enter_context(local_api(dsn, **api_kwargs))
            _query(client, report, "api_restart_retains_cache_and_snapshot", expected=cold)
            with _step(report, "pg_restart"):
                restart()
            _query(client, report, "pg_restart_retains_cache_and_snapshot", expected=cold)
            with _step(report, "resolve_and_job_survive_restarts") as row:
                response = client.post(RESOLVE, json=body)
                row["http_status"] = response.status_code
                require(response.status_code == 200 and response.json() == resolved)
                require(client.get(task_path).json()["job"]["result_current"])

            with _step(report, "delete_source_invalidates_snapshot"):
                index.delete_source("http-owner", "http-topic", "postgres")
                require(not client.get(task_path).json()["job"]["result_current"])
            _query(client, report, "deleted_snapshot_cache_cannot_bypass_encoder", status=503)
            with _step(report, "old_resolve_conflicts_without_body") as row:
                response = client.post(RESOLVE, json=body)
                row["http_status"] = response.status_code
                require(response.status_code == 409)
                require(response.json() == {"error": {"code": "snapshot_changed"}})
                require("text" not in response.text and TEXTS["postgres"] not in response.text)
            with _step(report, "restore_manifest_after_deletion"):
                _manifest_copy(manifest, raw)
            current = _query(client, report, "post_delete_cold_query")
            with _step(report, "deleted_text_not_returned"):
                require(len(current["evidence"]) == 2)
                require({hit["source_id"] for hit in current["evidence"]} == {"redis", "voice"})
                require(all(hit["text"] != TEXTS["postgres"] for hit in current["evidence"]))
                require(current["snapshot"]["data_revision"] > cold["snapshot"]["data_revision"])
                manifest.unlink()
            _query(client, report, "post_delete_hot_query_has_no_old_body", expected=current)
            with _step(report, "no_live_leases"):
                require(index.status("http-owner", "http-topic")["live_leases"] == 0)
            with _step(report, "owned_api_cleanup"):
                apis.close()
            with _step(report, "owned_redis_and_manifest_cleanup"):
                resources.close()
        report["status"] = "passed"
        report["checks"] = [row["name"] for row in report["steps"]]
        timings = {row["name"]: row["wall_seconds"] for row in report["steps"]}
        report["cold_query_seconds"] = timings["cold_hybrid_query"]
        report["hot_query_seconds"] = timings["hot_query_skips_unavailable_encoder"]
    except Exception:
        report.setdefault("stage", "owned_resource_cleanup")
        report["error_code"] = "verification_failed"
    report["wall_seconds"] = round(time.monotonic() - started, 6)
    return report
