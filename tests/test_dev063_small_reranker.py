"""Pure logic tests for DEV-063. No model dependencies or weights are required."""

import builtins
import json
import math
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from scripts import benchmark_dev063_small_reranker as benchmark


@pytest.fixture
def dataset():
    return benchmark.load_dataset(benchmark.DATASET)


def test_candidate_top_ten_and_reranking_cannot_add_missing_gold():
    query = benchmark.unit_vector([2, 0])
    corpus = {f"e{i:02}": benchmark.unit_vector([1, 0]) for i in reversed(range(11))}
    corpus["gold"] = benchmark.unit_vector([0, 1])
    candidates = benchmark.top_candidates(query, corpus)
    assert candidates == [f"e{i:02}" for i in range(10)]
    ranked = benchmark.reorder_candidates(candidates, list(range(10)))
    assert ranked == list(reversed(candidates))
    assert "gold" not in ranked
    assert benchmark.reorder_candidates(candidates, [1] * 10) == candidates


@pytest.mark.parametrize("vector", [[], [0, 0], [float("nan")], [float("inf")]])
def test_rejects_invalid_embedding(vector):
    with pytest.raises(ValueError, match="embedding norm"):
        benchmark.unit_vector(vector)


def test_normalizes_cls_vector_and_rejects_inconsistent_dimension():
    assert benchmark.unit_vector([3, 4]) == (0.6, 0.8)
    with pytest.raises(ValueError):
        benchmark.top_candidates((1.0, 0.0), {"e": (1.0,)})


@pytest.mark.parametrize("logits", [[], [1, 2], [math.nan], [math.inf]])
def test_rejects_invalid_reranker_logits(logits):
    with pytest.raises(ValueError, match="reranker logits"):
        benchmark.reorder_candidates(["e"], logits)


def test_stage_metrics_use_gold_counts_and_exclude_unknown_from_recall(dataset):
    multi = next(q for q in dataset.data.queries if len(q.relevant_ids) == 2)
    unknown = next(q for q in dataset.data.queries if not q.relevant_ids)
    subset = replace(dataset, data=dataset.data.model_copy(update={"queries": [multi, unknown]}))
    first, second = multi.relevant_ids
    distractors = [e.id for e in dataset.data.evidence if e.id not in (first, second)][:8]
    candidate = [*distractors[:3], first, *distractors[3:], second]
    reranked = [second, first, *distractors]

    coarse = benchmark.stage_report(
        subset, {multi.id: candidate, unknown.id: [first]}, "candidate", mock=True
    )
    fine = benchmark.stage_report(
        subset, {multi.id: reranked, unknown.id: [first]}, "reranked", mock=True
    )
    assert coarse["recall_at_5"] == 0.5
    assert coarse["mrr_at_5"] == 0.25
    assert fine["recall_at_5"] == fine["mrr_at_5"] == 1.0
    assert coarse["recall_at_10"] == fine["recall_at_10"] == 1.0
    assert coarse["unanswerable_empty_rate"] == fine["unanswerable_empty_rate"] == 0.0
    assert fine["answerable_count"] == fine["unanswerable_count"] == 1


def test_answerability_diagnostic_uses_candidate_ids_and_keeps_raw_scores_exploratory(dataset):
    queries = dataset.data.queries
    evidence = {item.id: item for item in dataset.data.evidence}
    candidates = {query.id: list(evidence)[:10] for query in queries}
    captured = {}

    def observed(query, quotes):
        captured[query] = quotes
        return [float(index) for index in range(len(quotes))]

    ranked, _, reranker_signals = benchmark.reranker_stage_with_scores(
        dataset, candidates, observed
    )
    candidate_signals = {
        query.id: {"top1_evidence_id": candidates[query.id][0], "top1_cosine": 0.8}
        for query in queries
    }
    report = benchmark.answerability_diagnostic(
        dataset, candidate_signals, reranker_signals, ranked, mock=False
    )
    first = report["rows"][0]
    assert first["reranker_top1_evidence_id"] == candidates[queries[0].id][-1]
    assert first["reranker_top1_raw_logit"] == 9.0
    assert first["reranker_top1_top2_logit_gap"] == 1.0
    assert first["reranker_top1_is_gold"] == (
        candidates[queries[0].id][-1] in queries[0].relevant_ids
    )
    assert report["status"] == "exploratory_only"
    assert report["production_threshold"] is None
    assert report["signals"]["reranker_top1_raw_logit"]["interpretation"] == (
        "exploratory_on_this_frozen_dataset_only"
    )
    assert all(query.text not in json.dumps(report) for query in queries)
    assert all(item.quote not in json.dumps(report) for item in evidence.values())
    assert len(captured) == len(queries)


def test_score_ranges_report_overlap_without_fitting_a_threshold():
    rows = [
        {"answerable": True, "score": 0.8},
        {"answerable": True, "score": 0.9},
        {"answerable": False, "score": 0.75},
        {"answerable": False, "score": 0.85},
    ]
    report = benchmark.signal_summary(rows, "score")
    assert report["answerable"] == {"count": 2, "min": 0.8, "max": 0.9}
    assert report["unanswerable"] == {"count": 2, "min": 0.75, "max": 0.85}
    assert report["observed_ranges_strictly_separated"] is False


def test_only_candidate_quotes_reach_reranker(dataset):
    evidence = {e.id: e.quote for e in dataset.data.evidence}
    ids = list(evidence)[-10:]
    queries = list(dataset.data.queries)
    candidates = {q.id: ids for q in queries}
    calls = []

    def observed(query, quotes):
        calls.append((query, quotes))
        return list(range(len(quotes)))

    ranked, times = benchmark.reranker_stage(dataset, candidates, observed)
    assert calls == [(q.text, [evidence[key] for key in ids]) for q in queries]
    assert all(result == ids[::-1] for result in ranked.values())
    assert times["count"] == len(queries)


@pytest.mark.parametrize("field", ["queries", "evidence"])
def test_limits_item_counts(dataset, field):
    items = [getattr(dataset.data, field)[0]] * 101
    oversized = replace(dataset, data=dataset.data.model_copy(update={field: items}))
    with pytest.raises(ValueError, match="item count"):
        benchmark.validate_limits(oversized)


def test_limits_combined_text(dataset):
    query = dataset.data.queries[0].model_copy(update={"text": "问" * 4000})
    oversized = replace(dataset, data=dataset.data.model_copy(update={"queries": [query] * 25}))
    with pytest.raises(ValueError, match="text exceeds"):
        benchmark.validate_limits(oversized)


def test_mock_cli_writes_only_ids_and_metrics_without_model_imports(
    dataset, tmp_path, monkeypatch, capsys
):
    import_module = builtins.__import__

    def reject_model_import(name, *args, **kwargs):
        if name.split(".")[0] in {"torch", "transformers", "onnxruntime", "huggingface_hub"}:
            pytest.fail(f"mock attempted model import: {name}")
        return import_module(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", reject_model_import)
    result = tmp_path / "result.json"
    argv = ["--mock", "--output", str(result), "--wall-limit-seconds", "90"]
    assert benchmark.main(argv) == 0
    raw = result.read_text(encoding="utf-8")
    report = json.loads(raw)
    assert report["mode"] == "mock"
    assert report["dataset_sha256"] == benchmark.DATASET_SHA256
    assert report["model_approval"] is False
    assert report["answerability_threshold"] is None
    assert report["answerability_diagnostic"]["status"] == "mock_not_a_quality_measurement"
    assert report["assets"] == {}
    assert report["watchdog"]["limits_enforced_by_evaluator"] is False
    assert report["watchdog"]["requested_wall_limit_seconds"] == 90
    assert report["candidate"]["unanswerable_empty_rate"] == 0.0
    assert report["reranked"]["unanswerable_empty_rate"] == 0.0
    for item in dataset.data.evidence:
        assert item.quote not in raw
    for query in dataset.data.queries:
        assert query.text not in raw
        coarse = report["candidate"]["rankings"][query.id]
        fine = report["reranked"]["rankings"][query.id]
        assert len(coarse) == len(fine) == 10
        assert set(coarse) == set(fine)
    assert capsys.readouterr() == ("", "")
    with pytest.raises(SystemExit, match="2"):
        benchmark.main(argv)
    assert result.read_text(encoding="utf-8") == raw


def test_mock_cli_explicitly_selects_only_the_frozen_v4_dataset(tmp_path):
    result = tmp_path / "v4-result.json"
    assert benchmark.main(["--mock", "--dataset", "v4", "--output", str(result)]) == 0
    report = json.loads(result.read_text(encoding="utf-8"))
    assert report["dataset_version"] == "chinese-smoke-v4"
    assert report["dataset_sha256"] == benchmark.V4_DATASET_SHA256
    assert len(report["answerability_diagnostic"]["rows"]) == 20
    assert report["answerability_diagnostic"]["status"] == "mock_not_a_quality_measurement"


def test_cli_rejects_any_non_allowlisted_dataset(tmp_path):
    result = tmp_path / "result.json"
    with pytest.raises(SystemExit) as exc:
        benchmark.main(["--mock", "--dataset", str(benchmark.V4_DATASET), "--output", str(result)])
    assert exc.value.code == 2
    assert not result.exists()


def test_rejects_replaced_frozen_dataset(dataset, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(benchmark, "load_dataset", lambda _: replace(dataset, sha256="0" * 64))
    result = tmp_path / "result.json"
    assert benchmark.main(["--mock", "--output", str(result)]) == 2
    assert not result.exists()
    assert capsys.readouterr().err == "DEV-063 evaluation failed (ValueError)\n"


def test_model_route_binds_offline_revisions_and_records_local_weight_metadata(
    tmp_path, monkeypatch
):
    requests = []
    snapshots = {
        benchmark.SMALL_REPO: tmp_path / benchmark.SMALL_REVISION,
        benchmark.RERANKER_REPO: tmp_path / benchmark.RERANKER_REVISION,
    }
    for snapshot in snapshots.values():
        snapshot.mkdir()

    def resolve_snapshot(**kwargs):
        requests.append(kwargs)
        return str(snapshots[kwargs["repo_id"]])

    monkeypatch.setitem(
        sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=resolve_snapshot)
    )
    (snapshots[benchmark.SMALL_REPO] / benchmark.SMALL_WEIGHT).write_bytes(b"abc")
    reranker_onnx = snapshots[benchmark.RERANKER_REPO] / "onnx"
    reranker_onnx.mkdir()
    (reranker_onnx / "model.onnx").write_bytes(b"abcd")
    verified = []

    def record_snapshot_verification(snapshot, model):
        verified.append((snapshot, model))
        return {
            "files": model["files"],
            "total_bytes": sum(item["size"] for item in model["files"]),
        }

    monkeypatch.setattr(benchmark, "verify_snapshot", record_snapshot_verification)
    monkeypatch.setattr(benchmark, "load_small", lambda _: benchmark.mock_encode)
    monkeypatch.setattr(benchmark, "load_reranker", lambda _: benchmark.mock_rerank)
    for env in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(env, "0")
    result = tmp_path / "result.json"

    assert benchmark.main(["--cache-dir", str(tmp_path), "--output", str(result)]) == 0
    assert requests == [
        {
            "repo_id": "BAAI/bge-small-zh-v1.5",
            "revision": "7999e1d3359715c523056ef9478215996d62a620",
            "cache_dir": tmp_path,
            "allow_patterns": list(benchmark.SMALL_FILES),
            "local_files_only": True,
            "token": False,
        },
        {
            "repo_id": "BAAI/bge-reranker-base",
            "revision": "2cfc18c9415c912f9d8155881c133215df768a70",
            "cache_dir": tmp_path,
            "allow_patterns": list(benchmark.RERANKER_FILES),
            "local_files_only": True,
            "token": False,
        },
    ]
    assert [snapshot.name for snapshot, _ in verified] == [
        benchmark.SMALL_REVISION,
        benchmark.RERANKER_REVISION,
    ]
    assert [len(model["files"]) for _, model in verified] == [7, 6]
    assets = json.loads(result.read_text())["assets"]
    assert all(
        model["asset_manifest_sha256"] == benchmark.MODEL_ASSETS_SHA256
        for model in assets.values()
    )
    assert len(assets["small"]["verified_files"]) == 7
    assert len(assets["reranker"]["verified_files"]) == 6
    assert assets["small"]["weight_bytes"] == 3
    assert assets["reranker"]["weight_bytes"] == 4
    assert assets["small"]["weight_sha256"] == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    assert all(model["load_seconds"] >= 0 for model in assets.values())
