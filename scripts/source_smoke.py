"""Actual binary HTTP + PG + PDF/HTML/Markdown parsing + local BGE-M3; synthetic data."""

import hashlib
import importlib.util
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from http_import_smoke import local_api
from import_smoke import TEXTS, _run_worker, require
from vka_core.embedding_eval import ASSETS_SHA256, PROFILE
from vka_core.index_lifecycle import IndexRepository
from vka_core.source_jobs import SourceRepository
from vka_core.workspace import WorkspaceRepository

BASE = "/v1/topics/http-topic"


def _pdf():
    helper = Path(__file__).resolve().parents[1] / "tests/helpers/dev014_pdf.py"
    spec = importlib.util.spec_from_file_location("synthetic_pdf_fixture", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.synthetic_pdf([TEXTS["postgres"]], title="合成PostgreSQL说明")


def _upload(client, source, media, raw, key):
    response = client.post(
        BASE + "/source-uploads/" + source + "/" + key, content=raw, headers={"Content-Type": media}
    )
    require(response.status_code == 202)
    require(response.headers["cache-control"] == "no-store")
    job = response.json()["job"]
    require(client.get(BASE + "/collections/by-key/" + key).json()["job"] == job)
    return job


def prepare(dsn):
    repo = SourceRepository(dsn)
    repo.migrate()
    WorkspaceRepository(dsn).create_topic("http-owner", "http-topic", "合成来源测试")
    raw = _pdf()
    with local_api(dsn, sources=True) as client:
        policy = client.get(BASE + "/collection-policy").json()["policy"]
        require(policy["mode"] == "local_only" and not policy["network_authorized"])
        require(policy["search_provider"] == "not_configured")
        denied = client.post(
            BASE + "/collections",
            json={
                "key": "denied",
                "sources": [{"source_id": "web", "url": "https://example.org/a"}],
            },
        )
        require(denied.status_code == 403)
        unauthorized = client.post(
            BASE + "/source-uploads/a/b",
            content=b"x",
            headers={"Authorization": "invalid", "Content-Type": "text/plain"},
        )
        require(unauthorized.status_code == 401)
        job = _upload(client, "postgres", "application/pdf", raw, "pdf-v1")
        require(_upload(client, "postgres", "application/pdf", raw, "pdf-v1") == job)
    return dict(job=job, raw_hash=hashlib.sha256(raw).hexdigest())


def _collect(dsn):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    env.pop("PYTHONPATH", None)
    env["VKA_DATABASE_URL"] = dsn
    with tempfile.TemporaryDirectory(prefix="vka-source-smoke-worker-") as directory:
        result = subprocess.run(
            [sys.executable, "-B", "-m", "vka_worker.main", "--sources", "--once"],
            env=env,
            cwd=directory,
            capture_output=True,
            timeout=90,
        )
    require(result.returncode == 0)


def after_restart(dsn, state, model_root, assets, restart):
    resources, origins = [], []
    with local_api(dsn, sources=True, model_root=model_root, assets=assets) as client:
        require(
            client.get(BASE + "/collections/" + state["job"]["task_id"]).json()["job"]["state"]
            == "queued"
        )
        for source, media, raw, key in [
            ("postgres", "application/pdf", None, "pdf-v1"),
            (
                "redis",
                "text/html",
                b"<!--" + b"x" * 200000 + b"--><p>" + TEXTS["redis"].encode() + b"</p>",
                "html-v1",
            ),
            ("voice", "text/markdown", ("# 未来语音\n" + TEXTS["voice"]).encode(), "md-v1"),
        ]:
            job = state["job"] if raw is None else _upload(client, source, media, raw, key)
            _collect(dsn)
            pending = client.get(BASE + "/collections/" + job["task_id"]).json()["job"]
            require(pending["phase"] == "index_queued")
            resources.append(_run_worker(dsn, model_root, assets))
            done = client.get(BASE + "/collections/" + job["task_id"]).json()["job"]
            require(done["phase"] == "complete" and done["index"]["result_current"])
            document = next(i for i in done["index"]["inputs"] if i["source_id"] == source)
            url = BASE + "/sources/" + source + "/provenance"
            params = dict(version_sha256=document["version_sha256"])
            response = client.get(url, params=params)
            require(response.status_code == 200)
            provenance = response.json()["provenance"]
            expected_hash = state["raw_hash"] if raw is None else hashlib.sha256(raw).hexdigest()
            require(provenance["raw_sha256"] == expected_hash)
            require(provenance["media_type"] == media)
            origins.append(
                dict(
                    source_id=source,
                    raw_sha256=expected_hash,
                    version_sha256=document["version_sha256"],
                    raw_size=provenance["raw_size"],
                    page_count=provenance["page_count"],
                )
            )
        started = time.monotonic()
        response = client.post(
            BASE + "/search", json={"query": "资料和向量使用什么数据库保存？", "k": 3}
        )
        seconds = time.monotonic() - started
        require(response.status_code == 200)
        result = response.json()
        require(len(result["evidence"]) == 3 and result["evidence"][0]["source_id"] == "postgres")
        body = dict(
            snapshot={k: v for k, v in result["snapshot"].items() if k != "profile_id"},
            chunk_ids=[row["chunk_id"] for row in result["evidence"]],
        )
        resolved = client.post(BASE + "/evidence/resolve", json=body)
        require(resolved.status_code == 200 and resolved.json()["missing_chunk_ids"] == [])
    restart()
    with local_api(dsn, sources=True, model_root=model_root, assets=assets) as client:
        require(client.post(BASE + "/evidence/resolve", json=body).json() == resolved.json())
        for origin in origins:
            response = client.get(
                BASE + "/sources/" + origin["source_id"] + "/provenance",
                params={"version_sha256": origin["version_sha256"]},
            )
            require(response.status_code == 200)
            require(response.json()["provenance"]["raw_sha256"] == origin["raw_sha256"])
        cancelled = _upload(client, "cancel", "text/plain", b"cancel fixture", "cancel")
        require(
            client.post(BASE + "/collections/" + cancelled["task_id"] + "/cancel").json()[
                "cancelled"
            ]
        )
        require(
            client.get(BASE + "/collections/by-key/cancel").json()["job"]["state"] == "cancelled"
        )
        IndexRepository(dsn).delete_source("http-owner", "http-topic", "postgres")
        require(
            client.get(
                BASE + "/sources/postgres/provenance",
                params={"version_sha256": origins[0]["version_sha256"]},
            ).status_code
            == 404
        )
        stale = client.post(BASE + "/evidence/resolve", json=body)
        require(stale.status_code == 409 and "text" not in stale.text)
    return dict(
        schema_version=1,
        status="passed",
        transport="actual_loopback_http",
        corpus="synthetic_pdf_html_markdown",
        profile_id=PROFILE,
        assets_sha256=ASSETS_SHA256,
        model_approval=False,
        external_fetches=0,
        workers=resources,
        originals=origins,
        query_seconds=round(seconds, 3),
        top_source=result["evidence"][0]["source_id"],
        checks=[
            "auth_before_upload",
            "no_implicit_network",
            "upload_idempotency",
            "actual_pdf_subprocess",
            "html_over_json_limit",
            "complete_snapshot_merge",
            "real_local_model",
            "http_search_and_resolve",
            "raw_provenance",
            "two_pg_restarts",
            "cancel_by_key",
            "delete_invalidates_provenance",
        ],
        limitation=(
            "synthetic sources and candidate retrieval; no real URL/provider quality approval"
        ),
    )
