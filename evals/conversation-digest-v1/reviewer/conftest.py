"""Reuse only the established private-cluster safety fixture, not author assertions."""
import importlib.util
from pathlib import Path
import socket

import httpx
import pytest

root = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('review_owned_pg_fixture', root / 'tests/integration/conftest.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
pg_dsn = module.pg_dsn


@pytest.fixture(autouse=True)
def prohibit_real_model_network(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        assert sock.family == socket.AF_UNIX, 'Reviewer forbids real TCP/network'
        return original(sock, address)
    def forbidden(*args, **kwargs):
        raise AssertionError('Reviewer requires explicit MockTransport')
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', forbidden)
