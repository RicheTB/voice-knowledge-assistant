"""Isolated CPU evaluation of the pinned public BGE-M3 ONNX dense model.

This is an explicit development command, not an API/Worker default or business index.
All inference inputs remain local; optional packages are imported only when invoked.
"""

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import resource
import shutil
import sys
import time
import unicodedata
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from vka_core.model_assets import AssetManifest, verify_assets
from vka_core.retrieval_eval import RetrievalRun, load_dataset, read_json, score

REPO = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
PROFILE = "bge-m3-5617a9f-onnx-fp32-cpu-v1"
ASSETS_SHA256 = "f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b"
INT8_PROFILE = "bge-m3-5617a9f-onnx-int8-cpu-dev063"
INT8_ASSETS_SHA256 = "2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783"
PROFILE_BINDINGS = {
    PROFILE: ("float32", ASSETS_SHA256),
    INT8_PROFILE: ("int8", INT8_ASSETS_SHA256),
}
MAX_TOKENS = 512
DIMENSION = 1024
MAX_RSS = 4 * 1024**3
MAX_SECONDS = 600
MIN_INT8_DISK_FREE = 9 * 1024**3
ARTIFACT_VERSION = "bge-m3-local-eval-v2"


def rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value if sys.platform == "darwin" else value * 1024)


def check_budget(
    started: float, disk_path: Path | None = None, minimum_disk_free: int = 0
) -> None:
    if time.monotonic() - started > MAX_SECONDS or rss_bytes() > MAX_RSS:
        raise ValueError("evaluation resource limit exceeded")
    if disk_path is not None and minimum_disk_free:
        if shutil.disk_usage(disk_path).free < minimum_disk_free:
            raise ValueError("evaluation disk reserve breached")


def prepare_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        raise ValueError("invalid embedding input")
    if any(char == "\0" or 0xD800 <= ord(char) <= 0xDFFF for char in text):
        raise ValueError("invalid embedding input")
    return unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))


def normalized_vector(value: list[float]) -> list[float]:
    if len(value) != DIMENSION or any(not math.isfinite(x) for x in value):
        raise ValueError("invalid embedding output")
    norm = math.sqrt(sum(float(x) ** 2 for x in value))
    if not 0.99 <= norm <= 1.01:
        raise ValueError("unexpected model normalization")
    return [float(x) / norm for x in value]


class BgeM3Encoder:
    def __init__(self, root: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(root / "onnx/tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()  # Batch size is one; no hidden padding/truncation.
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        options.add_session_config_entry("session.disable_prepacking", "1")
        options.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(root / "onnx/model.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.session.disable_fallback()
        if self.session.get_providers() != ["CPUExecutionProvider"]:
            raise ValueError("unexpected model provider")
        inputs = {item.name: item.type for item in self.session.get_inputs()}
        if inputs != {"input_ids": "tensor(int64)", "attention_mask": "tensor(int64)"}:
            raise ValueError("unexpected model inputs")
        if "sentence_embedding" not in {x.name for x in self.session.get_outputs()}:
            raise ValueError("unexpected model outputs")

    def encode(self, text: str) -> tuple[list[float], int]:
        encoded = self.tokenizer.encode(prepare_text(text), add_special_tokens=True)
        count = len(encoded.ids)
        if count > MAX_TOKENS or count < 3 or encoded.ids[0] != 0 or encoded.ids[-1] != 2:
            raise ValueError("input token limit or special-token mismatch")
        feeds = {
            "input_ids": self.np.asarray([encoded.ids], dtype=self.np.int64),
            "attention_mask": self.np.asarray([encoded.attention_mask], dtype=self.np.int64),
        }
        output = self.session.run(["sentence_embedding"], feeds)[0]
        if output.shape != (1, DIMENSION):
            raise ValueError("unexpected embedding shape")
        return normalized_vector(output[0].tolist()), count


def ranked_run(dataset, documents, queries, profile_id: str = PROFILE) -> tuple[RetrievalRun, dict]:
    if len(documents) != len(dataset.data.evidence) or len(queries) != len(dataset.data.queries):
        raise ValueError("embedding count mismatch")
    documents = [normalized_vector(v) for v in documents]
    queries = [normalized_vector(v) for v in queries]
    ranks, scores = {}, {}
    for query, vector in zip(dataset.data.queries, queries, strict=True):
        values = [
            (e.id, sum(a * b for a, b in zip(vector, doc, strict=True)))
            for e, doc in zip(dataset.data.evidence, documents, strict=True)
        ]
        values.sort(key=lambda item: (-item[1], item[0]))
        ranks[query.id] = [key for key, _ in values[:10]]
        scores[query.id] = [{"evidence_id": key, "cosine": value} for key, value in values[:10]]
    return (
        RetrievalRun(
            dataset_sha256=dataset.sha256,
            profile_id=profile_id,
            stage="candidate",
            rankings=ranks,
        ),
        scores,
    )


def percentile95(values: list[float]) -> float:
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def evaluate(
    dataset,
    encoder,
    started: float,
    profile_id: str = PROFILE,
    disk_path: Path | None = None,
    minimum_disk_free: int = 0,
) -> dict:
    if len(dataset.data.evidence) > 100 or len(dataset.data.queries) > 100:
        raise ValueError("evaluation corpus exceeds limit")
    if (
        sum(len(e.quote) for e in dataset.data.evidence)
        + sum(len(q.text) for q in dataset.data.queries)
        > 100_000
    ):
        raise ValueError("evaluation text exceeds limit")
    check_budget(started, disk_path, minimum_disk_free)
    mark = time.perf_counter()
    first, _ = encoder.encode(dataset.data.queries[0].text)
    first_seconds = time.perf_counter() - mark
    documents, query_vectors, token_counts, timings = [], [], [], []
    mark = time.perf_counter()
    for item in dataset.data.evidence:
        check_budget(started, disk_path, minimum_disk_free)
        vector, count = encoder.encode(item.quote)
        documents.append(vector)
        token_counts.append(count)
    document_seconds = time.perf_counter() - mark
    for item in dataset.data.queries:
        check_budget(started, disk_path, minimum_disk_free)
        mark = time.perf_counter()
        vector, count = encoder.encode(item.text)
        timings.append(time.perf_counter() - mark)
        query_vectors.append(vector)
        token_counts.append(count)
    check_budget(started, disk_path, minimum_disk_free)
    run, similarities = ranked_run(dataset, documents, query_vectors, profile_id)
    reports = {str(k): score(dataset, run, k) for k in (5, 10)}
    for report in reports.values():
        report["not_measured"] = [
            "answerability_abstention",
            "answer_faithfulness",
            "generated_citation_accuracy",
            "real_topic_generalization",
            "reranker_quality",
            "hardware_energy_cost",
        ]
    by_tag = {}
    exact_tag_recalls = {}
    for tag in ("single_hop", "multi_evidence", "negation", "entity", "mixed_language"):
        values = [
            Fraction(
                len(set(q.relevant_ids).intersection(run.rankings[q.id][:5])),
                len(q.relevant_ids),
            )
            for q in dataset.data.queries
            if tag in q.tags and q.relevant_ids
        ]
        exact_mean = sum(values, Fraction(0, 1)) / len(values) if values else None
        exact_tag_recalls[tag] = exact_mean
        by_tag[tag] = {
            "count": len(values),
            "recall_at_5": float(exact_mean) if exact_mean is not None else None,
        }
    tag_recalls = list(exact_tag_recalls.values())
    per_tag_recall_gate = (
        None
        if not any(value is not None for value in tag_recalls)
        else all(value is not None and value >= Fraction(4, 5) for value in tag_recalls)
    )
    recall_at_5 = reports["5"]["recall_at_k"]
    mrr_at_5 = reports["5"]["mrr_at_k"]
    recall_at_10 = reports["10"]["recall_at_k"]
    p95 = percentile95(timings)
    peak = rss_bytes()
    return {
        "run": run.model_dump(),
        "reports": reports,
        "similarities": similarities,
        "per_tag": by_tag,
        "measurement": {
            "first_inference_seconds": first_seconds,
            "document_encode_seconds": document_seconds,
            "documents_per_second": len(documents) / document_seconds,
            "warm_query_seconds": timings,
            "warm_query_p95_seconds": p95,
            "max_input_tokens": max(token_counts),
            "total_evidence_query_tokens": sum(token_counts),
            "peak_rss_bytes": peak,
            "repeat_query_max_abs_difference": max(
                abs(a - b) for a, b in zip(first, query_vectors[0], strict=True)
            ),
        },
        "quality_gate": {
            "recall_at_5": recall_at_5 >= 0.90 if recall_at_5 is not None else None,
            "mrr_at_5": mrr_at_5 >= 0.80 if mrr_at_5 is not None else None,
            "recall_at_10": recall_at_10 >= 0.95 if recall_at_10 is not None else None,
            "per_tag_recall": per_tag_recall_gate,
            "answerability_abstention_rate": None,
            "answerability_status": "not_measured",
            "model_approval": False,
        },
        "resource_gate": {
            "peak_rss": peak <= MAX_RSS,
            "document_seconds": document_seconds <= 60,
            "document_throughput": len(documents) / document_seconds >= 0.3,
            "warm_query_p95": p95 <= 3.0,
        },
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Local pinned BGE-M3 CPU evaluation; no download")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--model-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--profile-id", default=PROFILE)
    parser.add_argument("--precision", choices=("float32", "int8"), default="float32")
    parser.add_argument("--expected-assets-sha256", default=ASSETS_SHA256)
    args = parser.parse_args(argv)
    started = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()
    created_identity = None
    phase = "inputs"
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("output already exists")
        disk_path = args.model_root if args.precision == "int8" else None
        minimum_disk_free = MIN_INT8_DISK_FREE if disk_path is not None else 0
        check_budget(started, disk_path, minimum_disk_free)
        dataset = load_dataset(args.dataset)
        manifest_value, raw = read_json(args.assets)
        asset_digest = hashlib.sha256(raw).hexdigest()
        binding = PROFILE_BINDINGS.get(args.profile_id)
        if (
            binding is None
            or (args.precision, args.expected_assets_sha256) != binding
            or asset_digest != binding[1]
        ):
            raise ValueError("asset manifest digest mismatch")
        manifest = AssetManifest.model_validate(manifest_value)
        if manifest.repo_id != REPO or manifest.revision != REVISION:
            raise ValueError("unexpected model identity")
        phase = "asset_verification"
        check_budget(started, disk_path, minimum_disk_free)
        verified = verify_assets(args.model_root, manifest)
        check_budget(started, disk_path, minimum_disk_free)
        mark = time.perf_counter()
        phase = "model_load"
        encoder = BgeM3Encoder(args.model_root)
        load_seconds = time.perf_counter() - mark
        phase = "inference"
        artifact = evaluate(
            dataset,
            encoder,
            started,
            args.profile_id,
            disk_path,
            minimum_disk_free,
        )
        artifact.update(
            {
                "artifact_version": ARTIFACT_VERSION,
                "started_at": started_at,
                "execution": "real_local_onnx_inference",
                "model": {
                    "repo_id": REPO,
                    "revision": REVISION,
                    "profile_id": args.profile_id,
                    "assets_sha256": asset_digest,
                    "weights": verified,
                    "provider": "CPUExecutionProvider",
                    "precision": args.precision,
                    "batch_size": 1,
                    "intra_op_threads": 2,
                    "graph_optimization": "ORT_ENABLE_BASIC",
                    "prepacking": False,
                    "cpu_mem_arena": False,
                    "mem_pattern": False,
                    "max_tokens": MAX_TOKENS,
                    "truncation": False,
                    "query_instruction": "",
                    "pooling": "official_ONNX_sentence_embedding_CLS_L2",
                    "dimension": DIMENSION,
                    "preprocessing": "NFC_LF_v1",
                },
                "environment": {
                    "system": platform.system(),
                    "machine": platform.machine(),
                    "python": platform.python_version(),
                    "packages": {
                        key: importlib.metadata.version(key)
                        for key in ("onnxruntime", "tokenizers", "numpy")
                    },
                },
                "provider_inference_calls": 0,
            }
        )
        artifact["measurement"].update(
            {"load_seconds": load_seconds, "wall_seconds": time.monotonic() - started}
        )
        check_budget(started, disk_path, minimum_disk_free)
        phase = "output"
        payload = json.dumps(artifact, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        with args.output.open("x", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            created_identity = (info.st_dev, info.st_ino)
            handle.write(payload)
    except Exception:
        if created_identity is not None:
            try:
                info = args.output.lstat()
                if (info.st_dev, info.st_ino) == created_identity:
                    args.output.unlink()
            except OSError:
                pass
        print(f"Local embedding evaluation failed during {phase}.", file=sys.stderr)
        return 2
    print("Local embedding measurements saved; model approval remains false.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
