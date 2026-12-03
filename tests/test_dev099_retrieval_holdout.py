"""Focused structural gates for the independent DEV-099 retrieval holdout."""

import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from vka_core.retrieval_eval import load_dataset

from scripts import benchmark_dev063_small_reranker as benchmark
from scripts import watch_dev063_candidate as watchdog

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "evals/chinese-smoke-v5/dataset.json"


def test_v5_dataset_is_frozen_balanced_and_schema_valid():
    loaded = load_dataset(DATASET)
    queries = loaded.data.queries
    domains = "abcd"

    assert loaded.sha256 == benchmark.V5_DATASET_SHA256
    assert loaded.data.version == "chinese-smoke-v5"
    assert (len(loaded.data.documents), len(loaded.data.evidence), len(queries)) == (8, 32, 48)

    for domain in domains:
        prefix = f"v5-{domain}-"
        domain_queries = [item for item in queries if item.id.startswith(prefix)]
        assert len(domain_queries) == 12
        assert sum(bool(item.relevant_ids) for item in domain_queries) == 6
        assert sum(not item.relevant_ids for item in domain_queries) == 6
        assert all(item.id.startswith(prefix) for item in domain_queries)
        assert all(
            evidence_id.startswith(prefix)
            for item in domain_queries
            for evidence_id in item.relevant_ids
        )

    tag_counts = Counter(tag for item in queries for tag in item.tags)
    assert tag_counts["multi_evidence"] >= 8
    assert sum(not item.relevant_ids for item in queries) == 24


def test_v5_offline_benchmark_and_watchdog_explicitly_use_the_frozen_dataset(tmp_path, monkeypatch):
    result = tmp_path / "v5-result.json"
    assert benchmark.main(["--mock", "--dataset", "v5", "--output", str(result)]) == 0
    report = json.loads(result.read_text(encoding="utf-8"))
    assert report["dataset_version"] == "chinese-smoke-v5"
    assert report["dataset_sha256"] == benchmark.V5_DATASET_SHA256
    assert report["model_approval"] is False
    assert report["answerability_threshold"] is None
    assert report["answerability_diagnostic"]["status"] == "mock_not_a_quality_measurement"
    assert report["candidate"]["answerable_empty_rate"] == 0.0
    assert report["reranked"]["answerable_empty_rate"] == 0.0

    output = tmp_path / "watch-result.json"
    receipt = tmp_path / "watch.json"
    captured = {}

    class CompletedChild:
        returncode = 0

        def poll(self):
            return self.returncode

        def __init__(self, command, **kwargs):
            captured["command"] = command
            Path(command[command.index("--output") + 1]).write_text(
                '{"measurement":{"peak_rss_bytes":1024}}', encoding="utf-8"
            )

    monkeypatch.setattr(watchdog.subprocess, "Popen", CompletedChild)
    monkeypatch.setattr(
        watchdog.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=20 * 1024**3),
    )
    assert (
        watchdog.main(
            [
                "--candidate-dataset",
                "v5",
                "--mock",
                "--output",
                str(output),
                "--watch-output",
                str(receipt),
            ]
        )
        == 0
    )
    command = captured["command"]
    assert command[command.index("--dataset") + 1] == "v5"
    watch_report = json.loads(receipt.read_text(encoding="utf-8"))
    assert watch_report["candidate_dataset"] == "v5"
    assert watch_report["output_complete"] is True
