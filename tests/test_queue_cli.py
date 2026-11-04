import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module,args",
    [
        ("vka_core.queue_cli", ["migrate"]),
        ("vka_worker.main", ["--queue", "--once"]),
    ],
)
def test_queue_requires_explicit_database(module, args):
    result = subprocess.run(
        [sys.executable, "-m", module, *args], capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 2
    assert "VKA_DATABASE_URL is required" in result.stderr


@pytest.mark.parametrize(
    "module,args",
    [
        ("vka_core.queue_cli", ["migrate"]),
        ("vka_worker.main", ["--queue", "--once"]),
    ],
)
def test_invalid_dsn_is_redacted(module, args):
    env = dict(os.environ, VKA_DATABASE_URL="private-secret-invalid-dsn")
    result = subprocess.run(
        [sys.executable, "-m", module, *args], env=env, capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 2
    assert "private-secret" not in result.stderr + result.stdout
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "dsn",
    [
        "",
        " ",
        "dbname=postgres",
        "host=/tmp dbname=postgres",
        "host=, dbname=review user=review",
        "host=/private/tmp/nonexistent, dbname=review user=review",
    ],
)
def test_incomplete_dsn_cannot_use_ambient_database(monkeypatch, dsn):
    from vka_core.queue import QueueRepository

    def forbidden_connect(*args, **kwargs):
        pytest.fail("incomplete DSN must not connect to any database")

    monkeypatch.setattr("psycopg.connect", forbidden_connect)
    with pytest.raises(ValueError):
        QueueRepository(dsn)


@pytest.mark.parametrize(
    "module,args",
    [
        ("vka_core.queue_cli", ["migrate"]),
        ("vka_worker.main", ["--queue", "--once"]),
    ],
)
def test_empty_dsn_exits_without_default_database(module, args):
    env = dict(os.environ, VKA_DATABASE_URL="")
    result = subprocess.run(
        [sys.executable, "-m", module, *args], env=env, capture_output=True, text=True, timeout=5
    )
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
