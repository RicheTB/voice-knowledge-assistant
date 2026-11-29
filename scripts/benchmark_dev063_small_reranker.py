"""Evaluate DEV-063 using pinned HF cache snapshots on CPU, or a weight-free mock.

Run from an environment with vka_core installed. Use --mock for a logic smoke run.
For measured runs, an external watchdog must supervise this process, enforce the
requested limits, and write its own receipt with exit status, limit outcome,
observed wall time and peak RSS, and the SHA-256 of the result if available.
Model artifacts must already be in a trusted local Hugging Face Hub cache.
"""

import argparse
import hashlib
import json
import math
import os
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import mean

from vka_core.retrieval_eval import LoadedDataset, RetrievalRun, load_dataset, read_json, score

from scripts.download_dev063_models import verify_snapshot

DATASET = Path(__file__).resolve().parents[1] / "evals/chinese-smoke-v3/dataset.json"
DATASET_SHA256 = "5d5dec6d1c9489eb9633785e419f86b4e8d059092f0212088f7790b099002e36"
V4_DATASET = Path(__file__).resolve().parents[1] / "evals/chinese-smoke-v4/dataset.json"
V4_DATASET_SHA256 = "70395eaefb00a7d683744f7a51c48121522bec5f8e8cc1e55dd827cb93ee4238"
V5_DATASET = Path(__file__).resolve().parents[1] / "evals/chinese-smoke-v5/dataset.json"
V5_DATASET_SHA256 = "29e0d71a4f76607640c41ec4c25a11a796dc924e508bda78fda87d2bc555ea9e"
FROZEN_DATASETS = {
    "v3": (DATASET, DATASET_SHA256),
    "v4": (V4_DATASET, V4_DATASET_SHA256),
    "v5": (V5_DATASET, V5_DATASET_SHA256),
}
MODEL_ASSETS = (
    Path(__file__).resolve().parents[1]
    / "evals/dev063-model-candidates-v1/model-assets.json"
)
MODEL_ASSETS_SHA256 = "d09545b410dad4d3036808db1e05405b9ed7a7f6797a8cf00e7e0a7617ce6cb9"
SMALL_REPO = "BAAI/bge-small-zh-v1.5"
SMALL_REVISION = "7999e1d3359715c523056ef9478215996d62a620"
SMALL_WEIGHT = "model.safetensors"
SMALL_FILES = (
    "1_Pooling/config.json",
    "config.json",
    "model.safetensors",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
)
RERANKER_REPO = "BAAI/bge-reranker-base"
RERANKER_REVISION = "2cfc18c9415c912f9d8155881c133215df768a70"
RERANKER_WEIGHT = "onnx/model.onnx"
RERANKER_FILES = (
    "config.json",
    "onnx/model.onnx",
    "sentencepiece.bpe.model",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
)
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
TOP_K = 10
MAX_TOKENS = 512

Encode = Callable[[str, bool], Sequence[float]]
Rerank = Callable[[str, list[str]], Sequence[float]]


def validate_limits(dataset: LoadedDataset) -> None:
    data = dataset.data
    if len(data.queries) > 100 or len(data.evidence) > 100:
        raise ValueError("evaluation item count exceeds limit")
    if sum(len(q.text) for q in data.queries) + sum(len(e.quote) for e in data.evidence) > 100_000:
        raise ValueError("evaluation text exceeds limit")


def unit_vector(values: Sequence[float]) -> tuple[float, ...]:
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("invalid embedding norm")
    return tuple(value / norm for value in values)


def score_candidates(
    query: tuple[float, ...], corpus: dict[str, tuple[float, ...]]
) -> tuple[list[str], dict[str, float]]:
    similarities = {
        key: math.fsum(a * b for a, b in zip(query, vector, strict=True))
        for key, vector in corpus.items()
    }
    ranked = sorted(similarities, key=lambda key: (-similarities[key], key))[:TOP_K]
    return ranked, similarities


def top_candidates(query: tuple[float, ...], corpus: dict[str, tuple[float, ...]]) -> list[str]:
    return score_candidates(query, corpus)[0]


def reorder_candidates(candidates: list[str], logits: Sequence[float]) -> list[str]:
    if len(logits) != len(candidates) or not all(math.isfinite(logit) for logit in logits):
        raise ValueError("invalid reranker logits")
    # Stable sort preserves the coarse order on a tie.
    return [key for key, _ in sorted(zip(candidates, logits, strict=True), key=lambda x: -x[1])]


def stage_report(
    dataset: LoadedDataset, rankings: dict[str, list[str]], stage: str, *, mock: bool
) -> dict:
    run = RetrievalRun(
        dataset_sha256=dataset.sha256,
        profile_id="dev063-mock-v1" if mock else "dev063-bge-small-reranker-base-v1",
        stage=stage,
        rankings=rankings,
    )
    at_5, at_10 = (score(dataset, run, k) for k in (5, 10))
    return {
        "rankings": rankings,
        "recall_at_5": at_5["recall_at_k"],
        "recall_at_10": at_10["recall_at_k"],
        "mrr_at_5": at_5["mrr_at_k"],
        "answerable_empty_rate": at_5["answerable_empty_rate"],
        "unanswerable_empty_rate": at_5["unanswerable_empty_rate"],
        "answerable_count": at_5["answerable_count"],
        "unanswerable_count": at_5["unanswerable_count"],
    }


def latency(samples: list[float]) -> dict:
    return {
        "count": len(samples),
        "total_seconds": sum(samples),
        "mean_seconds": mean(samples),
        "p95_seconds": sorted(samples)[math.ceil(0.95 * len(samples)) - 1],
        "first_seconds": samples[0],
    }


def candidate_stage(dataset: LoadedDataset, encode: Encode) -> tuple[dict, dict, dict]:
    corpus, evidence_times, query_times, rankings, diagnostics = {}, [], [], {}, {}
    for item in dataset.data.evidence:
        started = time.perf_counter()
        corpus[item.id] = unit_vector(encode(item.quote, False))
        evidence_times.append(time.perf_counter() - started)
    for query in dataset.data.queries:
        started = time.perf_counter()
        vector = unit_vector(encode(query.text, True))
        query_times.append(time.perf_counter() - started)
        ranked, similarities = score_candidates(vector, corpus)
        rankings[query.id] = ranked
        diagnostics[query.id] = {
            "top1_evidence_id": ranked[0] if ranked else None,
            "top1_cosine": similarities[ranked[0]] if ranked else None,
        }
    return (
        rankings,
        {
            "evidence_encode": latency(evidence_times),
            "query_encode": latency(query_times),
        },
        diagnostics,
    )


def reranker_stage_with_scores(
    dataset: LoadedDataset, candidates: dict[str, list[str]], rerank: Rerank
) -> tuple[dict, dict, dict]:
    quotes = {item.id: item.quote for item in dataset.data.evidence}
    rankings, timings, diagnostics = {}, [], {}
    for query in dataset.data.queries:
        ids = candidates[query.id]
        started = time.perf_counter()
        logits = rerank(query.text, [quotes[key] for key in ids])
        timings.append(time.perf_counter() - started)
        rankings[query.id] = reorder_candidates(ids, logits)
        ordered_logits = sorted(logits, reverse=True)
        best_id = rankings[query.id][0] if rankings[query.id] else None
        diagnostics[query.id] = {
            "top1_evidence_id": best_id,
            "top1_raw_logit": ordered_logits[0] if ordered_logits else None,
            "top1_top2_logit_gap": (
                ordered_logits[0] - ordered_logits[1] if len(ordered_logits) > 1 else None
            ),
        }
    return rankings, latency(timings), diagnostics


def reranker_stage(
    dataset: LoadedDataset, candidates: dict[str, list[str]], rerank: Rerank
) -> tuple[dict, dict]:
    rankings, timings, _ = reranker_stage_with_scores(dataset, candidates, rerank)
    return rankings, timings


def score_range(values: list[float]) -> dict:
    return {
        "count": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }


def signal_summary(rows: list[dict], key: str) -> dict:
    grouped = {
        "answerable": [row[key] for row in rows if row["answerable"] and row[key] is not None],
        "unanswerable": [
            row[key] for row in rows if not row["answerable"] and row[key] is not None
        ],
    }
    answerable, unanswerable = grouped["answerable"], grouped["unanswerable"]
    disjoint = bool(answerable and unanswerable) and (
        max(answerable) < min(unanswerable) or max(unanswerable) < min(answerable)
    )
    return {
        "answerable": score_range(answerable),
        "unanswerable": score_range(unanswerable),
        "observed_ranges_strictly_separated": disjoint,
        "interpretation": "exploratory_on_this_frozen_dataset_only",
    }


def answerability_diagnostic(
    dataset: LoadedDataset,
    candidate_diagnostics: dict[str, dict],
    reranker_diagnostics: dict[str, dict],
    reranked: dict[str, list[str]],
    *,
    mock: bool,
) -> dict:
    query_by_id = {query.id: query for query in dataset.data.queries}
    evidence_by_id = {item.id for item in dataset.data.evidence}
    rows = []
    for query in dataset.data.queries:
        coarse = candidate_diagnostics[query.id]
        fine = reranker_diagnostics[query.id]
        fine_id = fine["top1_evidence_id"]
        rows.append(
            {
                "query_id": query.id,
                "answerable": bool(query.relevant_ids),
                "small_top1_evidence_id": coarse["top1_evidence_id"],
                "small_top1_cosine": coarse["top1_cosine"],
                "reranker_top1_evidence_id": fine_id,
                "reranker_top1_is_gold": bool(fine_id and fine_id in query.relevant_ids),
                "reranker_top1_raw_logit": fine["top1_raw_logit"],
                "reranker_top1_top2_logit_gap": fine["top1_top2_logit_gap"],
                "reranked_count": len(reranked[query.id]),
            }
        )
    # Ensure diagnostics are bound to the exact loaded dataset and do not leak text.
    if len(rows) != len(query_by_id) or any(
        row["small_top1_evidence_id"] not in evidence_by_id
        or row["reranker_top1_evidence_id"] not in evidence_by_id
        for row in rows
    ):
        raise ValueError("answerability diagnostics do not match the loaded dataset")
    return {
        "status": "mock_not_a_quality_measurement" if mock else "exploratory_only",
        "calibrated_probability": False,
        "production_threshold": None,
        "rows": rows,
        "signals": {
            "small_top1_cosine": signal_summary(rows, "small_top1_cosine"),
            "reranker_top1_raw_logit": signal_summary(rows, "reranker_top1_raw_logit"),
            "reranker_top1_top2_logit_gap": signal_summary(
                rows, "reranker_top1_top2_logit_gap"
            ),
        },
    }


def offline_snapshot(repo: str, revision: str, cache_dir: Path | None) -> Path:
    from huggingface_hub import snapshot_download

    allow_patterns = SMALL_FILES if repo == SMALL_REPO else RERANKER_FILES
    snapshot = Path(
        snapshot_download(
            repo_id=repo,
            revision=revision,
            cache_dir=cache_dir,
            allow_patterns=list(allow_patterns),
            local_files_only=True,
            token=False,
        )
    )
    if snapshot.name != revision:
        raise ValueError("offline model snapshot revision mismatch")
    return snapshot


def pinned_model_assets() -> tuple[dict, str]:
    manifest, raw = read_json(MODEL_ASSETS)
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MODEL_ASSETS_SHA256:
        raise ValueError("pinned model asset manifest changed")
    models = manifest.get("models")
    if not isinstance(models, dict) or set(models) != {"small", "reranker"}:
        raise ValueError("unexpected model asset manifest")
    expected = {
        "small": (SMALL_REPO, SMALL_REVISION),
        "reranker": (RERANKER_REPO, RERANKER_REVISION),
    }
    for key, (repo, revision) in expected.items():
        model = models[key]
        if (model.get("repo_id"), model.get("revision")) != (repo, revision):
            raise ValueError("unexpected pinned model identity")
    return models, digest


def weight_metadata(snapshot: Path, filename: str) -> dict:
    with (snapshot / filename).open("rb") as handle:
        return {
            "weight_file": filename,
            "weight_bytes": os.fstat(handle.fileno()).st_size,
            "weight_sha256": hashlib.file_digest(handle, "sha256").hexdigest(),
        }


def load_small(snapshot: Path) -> Encode:
    import torch
    from transformers import AutoModel, AutoTokenizer

    torch.set_num_threads(2)
    tokenizer = AutoTokenizer.from_pretrained(
        snapshot, local_files_only=True, trust_remote_code=False
    )
    model = (
        AutoModel.from_pretrained(
            snapshot, local_files_only=True, trust_remote_code=False, use_safetensors=True
        )
        .to(device="cpu", dtype=torch.float32)
        .eval()
    )

    def encode(text: str, is_query: bool) -> Sequence[float]:
        inputs = tokenizer(
            QUERY_PREFIX + text if is_query else text,
            truncation=True,
            max_length=MAX_TOKENS,
            return_tensors="pt",
        )
        with torch.inference_mode():
            return model(**inputs).last_hidden_state[0, 0].tolist()

    return encode


def load_reranker(snapshot: Path) -> Rerank:
    import onnxruntime as ort
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        snapshot, local_files_only=True, trust_remote_code=False
    )
    ort.disable_telemetry_events()
    session = ort.InferenceSession(
        str(snapshot / RERANKER_WEIGHT), providers=["CPUExecutionProvider"]
    )
    input_names = [item.name for item in session.get_inputs()]

    def rerank(query: str, quotes: list[str]) -> Sequence[float]:
        inputs = tokenizer(
            [query] * len(quotes),
            quotes,
            padding=True,
            truncation=True,
            max_length=MAX_TOKENS,
            return_tensors="np",
        )
        (logits,) = session.run(["logits"], {name: inputs[name] for name in input_names})
        if logits.shape != (len(quotes), 1):
            raise ValueError("unexpected reranker output shape")
        return logits[:, 0].tolist()

    return rerank


def mock_encode(text: str, _is_query: bool) -> Sequence[float]:
    return tuple(hashlib.sha256(text.encode("utf-8")).digest())


def mock_rerank(_query: str, quotes: list[str]) -> Sequence[float]:
    return [float(len(quote)) for quote in quotes]


def peak_rss_bytes() -> int | None:
    # ru_maxrss counts the entire process high-water mark, including model loads.
    if sys.platform in {"darwin", "linux"}:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024
    return None


def evaluate(dataset: LoadedDataset, args: argparse.Namespace) -> dict:
    validate_limits(dataset)
    assets = {}
    if args.mock:
        encode, rerank = mock_encode, mock_rerank
    else:
        # Set these before importing the optional model libraries.
        os.environ.update(
            HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1"
        )
        model_assets, manifest_digest = pinned_model_assets()
        small = offline_snapshot(SMALL_REPO, SMALL_REVISION, args.cache_dir)
        reranker = offline_snapshot(RERANKER_REPO, RERANKER_REVISION, args.cache_dir)
        verified_small = verify_snapshot(small, model_assets["small"])
        verified_reranker = verify_snapshot(reranker, model_assets["reranker"])
        assets = {
            "small": {
                "repo": SMALL_REPO,
                "revision": SMALL_REVISION,
                "asset_manifest_sha256": manifest_digest,
                "verified_files": verified_small["files"],
                "total_asset_bytes": verified_small["total_bytes"],
            },
            "reranker": {
                "repo": RERANKER_REPO,
                "revision": RERANKER_REVISION,
                "asset_manifest_sha256": manifest_digest,
                "verified_files": verified_reranker["files"],
                "total_asset_bytes": verified_reranker["total_bytes"],
            },
        }
        started = time.perf_counter()
        encode = load_small(small)
        assets["small"]["load_seconds"] = time.perf_counter() - started

    candidates, encode_times, candidate_diagnostics = candidate_stage(dataset, encode)
    del encode

    if not args.mock:
        started = time.perf_counter()
        rerank = load_reranker(reranker)
        assets["reranker"]["load_seconds"] = time.perf_counter() - started
    ranked, rerank_times, reranker_diagnostics = reranker_stage_with_scores(
        dataset, candidates, rerank
    )
    del rerank

    if not args.mock:
        assets["small"].update(weight_metadata(small, SMALL_WEIGHT))
        assets["reranker"].update(weight_metadata(reranker, RERANKER_WEIGHT))

    return {
        "report_version": "dev063-small-reranker-v1",
        "mode": "mock" if args.mock else "local_model",
        "dataset_version": dataset.data.version,
        "dataset_sha256": dataset.sha256,
        "top_k_candidates": TOP_K,
        "model_approval": False,
        "answerability_threshold": None,
        "rerank_scope": "permutation_of_candidates_only",
        "answerability_diagnostic": answerability_diagnostic(
            dataset,
            candidate_diagnostics,
            reranker_diagnostics,
            ranked,
            mock=args.mock,
        ),
        "candidate": stage_report(dataset, candidates, "candidate", mock=args.mock),
        "reranked": stage_report(dataset, ranked, "reranked", mock=args.mock),
        "assets": assets,
        "model_settings": None
        if args.mock
        else {
            "device": "cpu",
            "encode_pooling": "CLS",
            "encode_normalization": "L2",
            "query_prefix": QUERY_PREFIX,
            "max_input_tokens": MAX_TOKENS,
            "rerank_score": "raw_logit",
        },
        "measurement": {
            **encode_times,
            "rerank_per_query": rerank_times,
            "peak_rss_bytes": peak_rss_bytes(),
            "rss_scope": "whole_process_high_water_mark",
        },
        "watchdog": {
            "status": "external_receipt_not_available_in_evaluator",
            "limits_enforced_by_evaluator": False,
            "requested_wall_limit_seconds": args.wall_limit_seconds,
            "requested_rss_limit_bytes": args.rss_limit_bytes,
            "receipt_binding": "result_sha256",
        },
    }


def positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new exclusive JSON file")
    parser.add_argument("--mock", action="store_true", help="exercise logic without model weights")
    parser.add_argument("--cache-dir", type=Path, help="existing local Hugging Face Hub cache")
    parser.add_argument(
        "--dataset",
        choices=tuple(FROZEN_DATASETS),
        default="v3",
        help="frozen evaluation dataset (default: v3)",
    )
    parser.add_argument(
        "--wall-limit-seconds", type=positive_int, default=600, help="external watchdog only"
    )
    parser.add_argument(
        "--rss-limit-bytes", type=positive_int, default=4 * 1024**3, help="external watchdog only"
    )
    args = parser.parse_args(argv)
    if args.output.exists() or args.output.is_symlink():
        parser.error("--output must name a new file")
    try:
        dataset_path, expected_digest = FROZEN_DATASETS[args.dataset]
        dataset = load_dataset(dataset_path)
        if dataset.sha256 != expected_digest:
            raise ValueError("frozen dataset digest mismatch")
        report = (
            json.dumps(evaluate(dataset, args), indent=2, ensure_ascii=False, allow_nan=False)
            + "\n"
        )
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(report)
    except Exception as error:
        # Dependency and validation exceptions can contain data or raw tokenizer inputs.
        print(f"DEV-063 evaluation failed ({type(error).__name__})", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
