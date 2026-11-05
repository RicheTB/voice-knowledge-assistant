"""Owned loopback API process and synthetic HTTP -> PG -> actual model verification."""

import base64
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager

import httpx
from import_smoke import TEXTS, _run_worker, require
from vka_core.embedding_eval import ASSETS_SHA256, PROFILE
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_encoding import encode_vectors

PATH = "/v1/topics/http-topic/imports"


def upload(key):
    return dict(
        key=key,
        documents=[
            dict(
                source_id=s,
                filename=s + ".txt",
                content_base64=base64.b64encode(t.encode()).decode(),
            )
            for s, t in TEXTS.items()
        ],
    )


@contextmanager
def local_api(
    dsn,
    *,
    model_root=None,
    assets=None,
    mode="dense",
    cache_socket=None,
    token=None,
    web_dist=None,
    sources=False,
):
    # Reserve then release an ephemeral local port; a rare bind race fails the smoke.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.update(
        VKA_DATABASE_URL=dsn,
        VKA_API_IMPORTS_ENABLED="true",
        VKA_API_PORT=str(port),
        VKA_API_TOKEN=token if token is not None else secrets.token_urlsafe(32),
        VKA_API_OWNER_ID="http-owner",
        VKA_LOG_LEVEL="CRITICAL",
    )
    if sources:
        env["VKA_API_SOURCES_ENABLED"] = "true"
    if model_root is not None:
        env.update(
            VKA_API_SEARCH_ENABLED="true",
            VKA_SEARCH_MODEL_ROOT=str(model_root),
            VKA_SEARCH_ASSETS=str(assets),
            VKA_SEARCH_RETRIEVAL_MODE=mode,
        )
    if cache_socket is not None:
        env.update(
            VKA_SEARCH_CACHE_ENABLED="true",
            VKA_SEARCH_CACHE_SOCKET=str(cache_socket),
        )
    if web_dist is not None:
        env.update(VKA_API_WORKSPACE_ENABLED="true", VKA_WEB_DIST=str(web_dist))
    with tempfile.TemporaryDirectory(prefix="vka-http-smoke-") as directory:
        child = subprocess.Popen(
            [sys.executable, "-m", "vka_api.main"],
            cwd=directory,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                timeout=45 if model_root is not None else 10,
                trust_env=False,
                headers={"Authorization": "Bearer " + env["VKA_API_TOKEN"]},
            ) as c:
                deadline = time.monotonic() + 20
                while True:
                    if child.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("owned local API failed to start")
                    try:
                        if c.get("/health/live").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.05)
                yield c
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)


def prepare(dsn):
    repo = ImportRepository(dsn)
    repo.migrate()
    with local_api(dsn) as c:
        require(
            c.post(PATH, json=upload("http-v1"), headers={"Authorization": "bad"}).status_code
            == 401
        )
        response = c.post(PATH, json=upload("http-v1"))
        require(response.status_code == 202)
        task = response.json()["job"]
        require(c.get(PATH, params={"key": "http-v1"}).json()["job"] == task)
        require(c.post(PATH, json=upload("http-v1")).json()["job"] == task)
        require(response.headers["cache-control"] == "no-store")
    return dict(task=task)


def after_restart(dsn, state, model_root, assets, restart):
    task_id = state["task"]["task_id"]
    with local_api(dsn) as c:
        require(c.get(PATH + "/" + task_id).json()["job"]["state"] == "queued")
        try:
            resource = _run_worker(dsn, model_root, assets)
        except RuntimeError:
            job = c.get(PATH + "/" + task_id).json()["job"]
            return dict(
                status="failed",
                stage="worker",
                error_code=job["error_code"],
                job_state=job["state"],
                model_approval=False,
            )
        result = c.get(PATH + "/" + task_id).json()["job"]
        require(result["state"] == "succeeded" and result["result_current"])
    restart()
    query = "资料和向量使用什么数据库保存，导入成功如何保证一致性？"
    vector = encode_vectors([query], model_root, assets, lambda: True, threading.Event())[0]
    index = IndexRepository(dsn)
    lease = index.acquire("http-owner", "http-topic", PROFILE)
    try:
        hits = index.search_leased(
            "http-owner", "http-topic", lease["lease_token"], PROFILE, vector
        )
        require(hits and hits[0]["source_id"] == "postgres" and len(hits) == 3)
    finally:
        index.release("http-owner", "http-topic", lease["lease_token"])
    with local_api(dsn) as c:
        require(c.get(PATH, params={"key": "http-v1"}).json()["job"] == result)
        require(c.post(PATH, json=upload("http-v1")).json()["job"] == result)
        cancelled = c.post(PATH, json=upload("cancel-v1")).json()["job"]
        repo = ImportRepository(dsn)
        claim = repo.claim_import("http-late-worker")
        require(str(claim["id"]) == cancelled["task_id"])
        require(c.post(PATH + "/" + cancelled["task_id"] + "/cancel").json()["cancelled"])
        try:
            repo.publish(claim["id"], claim["lease_token"], [vector] * 3)
        except ImportJobError:
            pass
        else:
            raise AssertionError("cancelled HTTP import published")
        require(c.get(PATH + "/" + cancelled["task_id"]).json()["job"]["state"] == "cancelled")
        require(c.get(PATH.replace("/http-topic/", "/other/") + "/" + task_id).status_code == 404)
    return dict(
        schema_version=1,
        status="passed",
        model_approval=False,
        evidence_kind="synthetic real loopback HTTP pipeline; not product acceptance",
        assets_sha256=ASSETS_SHA256,
        profile_id=PROFILE,
        source_count=3,
        import_resource=resource,
        query_top_source=hits[0]["source_id"],
        query_top_score=hits[0]["score"],
        checks=[
            "token required on actual API process",
            "upload contents without source files",
            "queued receipt survives API and PG restart",
            "actual supervised BGE-M3 worker",
            "success status and canonical retry survive second PG and API restart",
            "actual query encoding and leased retrieval",
            "HTTP cancellation fences worker",
            "topic isolation",
            "no-store on success",
            "owned API processes stopped",
        ],
    )
