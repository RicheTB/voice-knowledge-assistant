"""Per-test databases exist only inside the explicitly provisioned scratch cluster."""

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


@pytest.fixture
def pg_dsn():
    admin = os.environ.get("PGTEST_DSN")
    root = os.environ.get("PGTEST_CLUSTER_ROOT")
    if not admin or not root:
        pytest.skip("Run scripts/test_pg_queue.py to provision isolated PostgreSQL")
    root_path = Path(root).resolve()
    info = conninfo_to_dict(admin)
    assert root_path.name.startswith("vka-pg-") and root_path.parent == Path("/private/tmp/vka-dev014-review-pg")
    assert info["host"] == str(root_path / "socket")
    assert (root_path / "DEV002_TEST_CLUSTER").is_file()
    name = "test_" + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(admin, dbname=name)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def queue_repo(pg_dsn):
    from vka_core.queue import QueueRepository

    repo = QueueRepository(pg_dsn)
    repo.migrate()
    return repo


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    for key in os.environ:
        if key.upper().startswith("VKA_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
