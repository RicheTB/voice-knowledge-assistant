"""Regression harness evidence and optimization-safety checks; no model or PG."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def harness():
    spec = importlib.util.spec_from_file_location("vector_smoke", ROOT / "scripts/vector_smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_frozen_real_batch_and_evidence_pass():
    module = harness()
    corpus, _ = module.verified_corpus(ROOT / "evals/pgvector-smoke-v1/encoded-corpus.json")
    assert len(corpus.queries) == 17
    assert sum(len(d.chunks) for d in corpus.documents) == 18


@pytest.mark.parametrize("mutation", ["profile", "duplicate_query", "vector"])
def test_unreviewed_batch_never_connects(tmp_path, monkeypatch, mutation):
    module = harness()
    value = json.loads((ROOT / "evals/pgvector-smoke-v1/encoded-corpus.json").read_text())
    if mutation == "profile":
        value["profile"]["model_revision"] = "forged"
    elif mutation == "duplicate_query":
        value["queries"].append(value["queries"][0])
    else:
        value["queries"][0]["vector"] = [1.0] + [0.0] * 1023
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(value))
    repository = Mock()
    monkeypatch.setattr(module, "VectorRepository", repository)
    with pytest.raises(ValueError, match="unreviewed"):
        module.prepare("must-not-connect", path)
    repository.assert_not_called()


def test_broken_encoding_evidence_rejected(tmp_path, monkeypatch):
    module = harness()
    target = tmp_path / "evals/pgvector-smoke-v1"
    target.mkdir(parents=True)
    original = ROOT / "evals/pgvector-smoke-v1"
    watch = json.loads((original / "encoding-watch.json").read_text())
    watch["reason"] = "monitor_failed"
    (target / "encoding-watch.json").write_text(json.dumps(watch))
    (target / "provenance.json").write_bytes((original / "provenance.json").read_bytes())
    monkeypatch.setattr(module, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="encoding evidence"):
        module.verified_corpus(original / "encoded-corpus.json")


def test_optimized_python_keeps_checks_and_deletion(tmp_path):
    # This child deliberately uses -O, so assertions cannot be the test oracle.
    program = """
import sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
import vector_smoke as m
try:
    m.require(False, "must fail")
except ValueError:
    pass
else:
    raise RuntimeError("optimized check disappeared")
class Repo:
    count = 0
    def search(self, *a):
        return [{"source_id":"d", "chunk_id":"c"}]
    def ingest(self, *a):
        return {"generation_id":"second"}
    def delete_source(self, *a):
        self.count += 1
        return True
r = Repo()
m.VectorRepository = lambda _: r
corpus = SimpleNamespace(queries=[SimpleNamespace(vector=[])],
    profile=SimpleNamespace(profile_id="p"), documents=[SimpleNamespace(source_id="d")])
state = {"corpus":corpus, "generation":{"generation_id":"first"},
    "saved_hits":[{"source_id":"d", "chunk_id":"c"}], "report":{}}
try:
    m.after_restart("fake",state)
except ValueError as e:
    if str(e) != "deleted source remains visible" or r.count != 2:
        raise RuntimeError("wrong failure or skipped delete")
else:
    raise RuntimeError("deleted source incorrectly passed")
"""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    run = subprocess.run(
        [sys.executable, "-O", "-c", program, str(ROOT / "scripts")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert run.returncode == 0, run.stderr
