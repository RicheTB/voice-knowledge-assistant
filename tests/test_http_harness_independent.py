"""Franklin independent no-PG/no-model harness faults; integrated by main."""

import importlib
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from vka_api.main import create_app
from vka_core.config import Settings

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    for name in tuple(os.environ):
        if name.upper().startswith(("VKA_", "PG")):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)


def test_framework_405_retains_allow_header():
    import asyncio

    token = "synthetic_review_token_0123456789"

    async def scenario():
        app = create_app(
            Settings(
                _env_file=None,
                api_imports_enabled=True,
                api_token=token,
                database_url="host=/private/tmp/unused user=test dbname=test",
            )
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 123)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            r = await client.delete(
                "/v1/topics/t/imports", headers={"Authorization": "Bearer " + token}
            )
            assert r.status_code == 405
            assert r.json() == {"error": {"code": "method_not_allowed"}}
            assert r.headers.get("allow"), dict(r.headers)

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["prepare", "after_restart"])
def test_smoke_failure_preserves_report_before_cluster_cleanup(monkeypatch, tmp_path, stage):
    # ALL process execution and queue calls are replaced. The harness only creates
    # and removes its own scratch directory; no postgres, sockets or model is run.
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    harness = importlib.import_module("test_pg_queue")
    smoke = importlib.import_module("http_import_smoke")
    import vka_core.queue as queue

    report = tmp_path / "failure.json"
    monkeypatch.setattr(
        harness.sys,
        "argv",
        [
            "test_pg_queue.py",
            "--import-smoke-only",
            "--http-import-report",
            str(report),
            "--model-root",
            str(tmp_path / "no-model"),
            "--assets",
            str(tmp_path / "no-assets"),
        ],
    )
    monkeypatch.setattr(harness.shutil, "which", lambda name: "/private/tmp/fake-" + name)
    monkeypatch.setattr(
        harness.subprocess, "check_output", lambda *args, **kw: "postgres (PostgreSQL) 17.0"
    )
    roots = []

    def process(args, **kw):
        if args[0].endswith("initdb"):
            data = Path(args[args.index("-D") + 1])
            data.mkdir()
            roots.append(data.parent)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(harness.subprocess, "run", process)

    class FakeQueue:
        def __init__(self, dsn):
            pass

        def migrate(self):
            pass

        def enqueue(self, key):
            return {"id": "synthetic-task"}

        def events(self, task_id):
            return []

        def get(self, task_id):
            return {"state": "queued"}

    monkeypatch.setattr(queue, "QueueRepository", FakeQueue)

    def fail(*args):
        raise RuntimeError("synthetic stage failure")

    monkeypatch.setattr(
        smoke, "prepare", fail if stage == "prepare" else lambda *args: {"task": {}}
    )
    monkeypatch.setattr(smoke, "after_restart", fail)
    with pytest.raises(RuntimeError, match="synthetic stage failure"):
        harness.main()
    assert roots and all(not path.exists() for path in roots), (
        "harness must clean its owned scratch"
    )
    assert report.exists(), (
        f"{stage}: failure escaped, scratch/logs removed, requested report missing"
    )
