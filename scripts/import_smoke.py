"""Synthetic TXT -> restarted PG job -> supervised real CPU model -> leased search."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from vka_core.embedding_eval import ASSETS_SHA256, PROFILE, REVISION
from vka_core.import_jobs import ImportJobError, ImportRepository, load_documents
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_encoding import encode_vectors

TEXTS = {
    "postgres": (
        "项目的知识库使用PostgreSQL和pgvector保存资料与向量。"
        "导入任务保存在PostgreSQL，Worker领取任务后在本机计算向量。"
        "资料、索引和成功状态同事务提交。"
    ),
    "redis": (
        "Redis用于缓存高频查询结果。缓存必须包含用户、主题和索引版本，"
        "删除资料后不能继续返回旧缓存。当前导入任务使用PostgreSQL队列。"
    ),
    "voice": (
        "未来语音需要双向会话，用户可以随时打断。语音结束只保存通话总结，"
        "不保留原始录音。第一版先完成本机文本功能。"
    ),
}


def require(condition):
    if not condition:
        raise RuntimeError("import smoke assertion failed")


def prepare(dsn):
    repo = ImportRepository(dsn)
    repo.migrate()
    # Source files disappear before Worker starts: only the durable snapshot can work.
    with tempfile.TemporaryDirectory(prefix="vka-import-smoke-") as directory:
        entries = []
        for source, body in TEXTS.items():
            path = Path(directory) / (source + ".txt")
            path.write_text(body)
            entries.append(dict(source_id=source, path=str(path)))
        documents = load_documents(entries)
        task = repo.submit("smoke-owner", "smoke-topic", documents, "synthetic-v1")
    return dict(task=task, documents=documents)


def _run_worker(dsn, model_root, assets):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env["VKA_DATABASE_URL"] = dsn
    command = [
        sys.executable,
        "-m",
        "vka_worker.main",
        "--imports",
        "--once",
        "--model-root",
        str(model_root),
        "--assets",
        str(assets),
    ]
    started = time.monotonic()
    peak, samples = 0, 0
    with tempfile.TemporaryDirectory(prefix="vka-import-worker-") as directory:
        child = subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while child.poll() is None:
                if time.monotonic() - started > 150:
                    raise RuntimeError("import smoke wall limit")
                rows = subprocess.check_output(
                    ["/bin/ps", "-axo", "pid=,ppid=,rss="], text=True, timeout=2
                )
                processes = [tuple(map(int, line.split())) for line in rows.splitlines()]
                owned = {child.pid}
                while True:
                    expanded = owned | {pid for pid, parent, _ in processes if parent in owned}
                    if expanded == owned:
                        break
                    owned = expanded
                peak = max(peak, sum(rss * 1024 for pid, _, rss in processes if pid in owned))
                samples += 1
                time.sleep(0.1)
            if child.returncode:
                raise RuntimeError("real import worker failed; inspect task's static error code")
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    import signal

                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=3)
    return dict(
        wall_seconds=round(time.monotonic() - started, 3),
        sampled_worker_tree_peak_rss_bytes=peak,
        rss_samples=samples,
    )


def after_restart(dsn, state, model_root, assets, restart):
    repo = ImportRepository(dsn)
    task_id = state["task"]["task_id"]
    require(repo.get_import("smoke-owner", "smoke-topic", task_id)["state"] == "queued")
    try:
        resource = _run_worker(dsn, model_root, assets)
    except RuntimeError:
        job = repo.get_import("smoke-owner", "smoke-topic", task_id)
        return dict(
            schema_version=1,
            status="failed",
            stage="worker",
            job_state=job["state"],
            error_code=job["error_code"],
            model_approval=False,
        )
    result = repo.get_import("smoke-owner", "smoke-topic", task_id)
    require(result["state"] == "succeeded" and result["result_current"])
    require(resource["sampled_worker_tree_peak_rss_bytes"] <= 4 * 1024**3)
    restart()
    require(repo.get_import("smoke-owner", "smoke-topic", task_id) == result)
    require(repo.submit("smoke-owner", "smoke-topic", state["documents"], "synthetic-v1") == result)
    question = "资料和向量使用什么数据库保存，导入成功如何保证一致性？"
    started = time.monotonic()
    vector = encode_vectors([question], model_root, assets, lambda: True, threading.Event())[0]
    query_seconds = time.monotonic() - started
    index = IndexRepository(dsn)
    lease = index.acquire("smoke-owner", "smoke-topic", PROFILE)
    hits = index.search_leased("smoke-owner", "smoke-topic", lease["lease_token"], PROFILE, vector)
    require(hits and hits[0]["source_id"] == "postgres")
    require({h["text"] for h in hits} == set(TEXTS.values()))
    cancelled = repo.submit("smoke-owner", "smoke-topic", state["documents"], "cancelled-v1")
    claim = repo.claim_import("late-worker")
    require(repo.cancel_import("smoke-owner", "smoke-topic", cancelled["task_id"]))
    try:
        repo.publish(claim["id"], claim["lease_token"], [vector] * 3)
    except ImportJobError as exc:
        require(exc.code == "lease_lost")
    else:
        raise AssertionError("cancelled publication succeeded")
    index.delete_source("smoke-owner", "smoke-topic", "postgres")
    require(not repo.get_import("smoke-owner", "smoke-topic", task_id)["result_current"])
    require(
        all(
            h["source_id"] != "postgres"
            for h in index.search_leased(
                "smoke-owner", "smoke-topic", lease["lease_token"], PROFILE, vector
            )
        )
    )
    require(
        index.resolve_leased(
            "smoke-owner", "smoke-topic", lease["lease_token"], PROFILE, [hits[0]["chunk_id"]]
        )
        == []
    )
    index.release("smoke-owner", "smoke-topic", lease["lease_token"])
    return dict(
        schema_version=1,
        status="passed",
        model_approval=False,
        evidence_kind="synthetic pipeline smoke; not retrieval quality acceptance",
        model_revision=REVISION,
        assets_sha256=ASSETS_SHA256,
        profile_id=PROFILE,
        source_count=3,
        chunk_count=3,
        dataset_sha256=hashlib.sha256(
            json.dumps(TEXTS, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        import_resource=resource,
        query_encode_seconds=round(query_seconds, 3),
        query_top_source=hits[0]["source_id"],
        query_top_score=hits[0]["score"],
        checks=[
            "source files removed before execution",
            "queued task survives PG restart",
            "actual supervised BGE-M3 CPU import",
            "published index survives second PG restart",
            "canonical retry after payload purge",
            "actual query encoding and leased retrieval",
            "cancelled late publication rejected",
            "deleted hit and citation filtered",
            "stale historical job result is not current",
        ],
    )
