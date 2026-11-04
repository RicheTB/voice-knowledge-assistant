"""Actual HTTP upload -> Worker -> HTTP text search and snapshot revalidation."""

import time

from http_import_smoke import PATH, local_api, prepare  # noqa: F401
from import_smoke import _run_worker, require
from vka_core.embedding_eval import ASSETS_SHA256, PROFILE
from vka_core.index_lifecycle import IndexRepository

SEARCH = "/v1/topics/http-topic/search"
RESOLVE = "/v1/topics/http-topic/evidence/resolve"


def after_restart(dsn, state, model_root, assets, restart):
    index = IndexRepository(dsn)
    with local_api(dsn, model_root=model_root, assets=assets) as c:
        require(c.post(SEARCH, json={"query": "尚无索引"}).status_code == 409)
        require(
            c.post(SEARCH, json={"query": "未认证"}, headers={"Authorization": "bad"}).status_code
            == 401
        )
        resource = _run_worker(dsn, model_root, assets)
        job = c.get(PATH + "/" + state["task"]["task_id"]).json()["job"]
        require(job["state"] == "succeeded")
        started = time.monotonic()
        response = c.post(
            SEARCH, json={"query": "资料和向量使用什么数据库保存，导入成功如何保证一致性？", "k": 3}
        )
        query_seconds = time.monotonic() - started
        require(response.status_code == 200)
        require(response.headers["cache-control"] == "no-store")
        result = response.json()
        require(
            result["result_kind"] == "evidence_candidates" and result["retrieval_mode"] == "dense"
        )
        require(len(result["evidence"]) == 3 and result["evidence"][0]["source_id"] == "postgres")
        require(index.status("http-owner", "http-topic")["live_leases"] == 0)
        body = dict(
            snapshot={k: v for k, v in result["snapshot"].items() if k != "profile_id"},
            chunk_ids=[row["chunk_id"] for row in result["evidence"]],
        )
        resolved = c.post(RESOLVE, json=body)
        require(resolved.status_code == 200 and resolved.json()["missing_chunk_ids"] == [])
        require(
            [row["text"] for row in resolved.json()["evidence"]]
            == [row["text"] for row in result["evidence"]]
        )
    restart()
    with local_api(dsn, model_root=model_root, assets=assets) as c:
        require(c.post(RESOLVE, json=body).json() == resolved.json())
        require(c.get(PATH + "/" + state["task"]["task_id"]).json()["job"]["result_current"])
        index.delete_source("http-owner", "http-topic", "postgres")
        stale = c.post(RESOLVE, json=body)
        require(
            stale.status_code == 409 and stale.json() == {"error": {"code": "snapshot_changed"}}
        )
        require(index.status("http-owner", "http-topic")["live_leases"] == 0)
        require("text" not in stale.text)
    return dict(
        schema_version=1,
        status="passed",
        transport="actual_loopback_http",
        corpus="three_synthetic_txt",
        profile_id=PROFILE,
        assets_sha256=ASSETS_SHA256,
        model_approval=False,
        worker=resource,
        query_seconds=round(query_seconds, 3),
        top_source=result["evidence"][0]["source_id"],
        top_score=result["evidence"][0]["score"],
        evidence_count=3,
        checks=[
            "unauthorized_rejected",
            "no_active_conflict",
            "http_txt_upload",
            "real_model_worker",
            "real_http_query",
            "http_resolve",
            "no_live_leases",
            "two_pg_restarts",
            "api_restart",
            "deletion_snapshot_conflict",
        ],
        limitation="candidate retrieval only; unanswerable gate remains FAIL",
    )
