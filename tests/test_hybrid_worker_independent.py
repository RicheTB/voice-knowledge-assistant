"""Regression probe for lexical asset failure; real Worker/index methods, fake queue/model.

The test must not connect to PostgreSQL; injected lexical failure precedes DB entry.
"""

import logging
import threading
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from vka_core import lexical, local_encoding
from vka_core.import_jobs import import_profile
from vka_core.index_lifecycle import IndexRepository
from vka_worker.main import _poll_imports


def test_lexical_asset_failure_is_bounded_static_index_failure_not_unhandled(monkeypatch, caplog):
    text = "合成词典损坏测试"
    task = dict(id=uuid4(), lease_token=uuid4())
    failures = []
    index = IndexRepository("host=/private/tmp/never-opened user=synthetic dbname=synthetic")

    def forbidden_db():
        pytest.fail("lexical failure must occur before any PG connection")

    monkeypatch.setattr(index, "_transaction", forbidden_db)

    def broken_dictionary(_text):
        raise lexical.LexicalError("lexical_unavailable")

    monkeypatch.setattr(lexical, "document_terms", broken_dictionary)
    monkeypatch.setattr(
        local_encoding, "encode_vectors", lambda *args, **kw: [[1.0] + [0.0] * 1023]
    )

    def publish(task_id, token, vectors, *, stop):
        assert (task_id, token) == (task["id"], task["lease_token"])
        return index.ingest(
            "owner",
            "topic",
            import_profile(),
            [
                dict(
                    source_id="synthetic",
                    normalized_text=text,
                    version_sha256=sha256(text.encode()).hexdigest(),
                    chunker_id="span-v1",
                    chunks=[
                        dict(
                            key="a", ordinal=0, start=0, end=len(text), text=text, vector=vectors[0]
                        )
                    ],
                )
            ],
            "synthetic-import",
        )

    repo = SimpleNamespace(
        recover_imports=lambda: None,
        claim_import=lambda _: task,
        payload=lambda *args: {"documents": [{"chunks": [{"text": text}]}]},
        heartbeat=lambda *args: True,
        publish=publish,
        fail_import=lambda task_id, token, code: failures.append((task_id, token, code)),
    )
    args = SimpleNamespace(model_root=Path("/unused"), assets=Path("/unused"))
    with caplog.at_level(logging.ERROR):
        result = _poll_imports(repo, args, "worker", threading.Event(), logging.getLogger("review"))
    assert result == 2
    assert failures == [(task["id"], task["lease_token"], "index_failed")]
    assert "code=index_failed" in caplog.text and "合成词典损坏测试" not in caplog.text
