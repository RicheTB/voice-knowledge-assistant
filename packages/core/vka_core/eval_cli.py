"""File-based evaluation CLI; no external services, weights or database access."""

import argparse
import json
import os
import sys
from pathlib import Path

from vka_core.retrieval_eval import lexical_baseline, load_dataset, load_run, score


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline evidence retrieval evaluation")
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument(
        "--output", required=True, type=Path, help="New JSON report; never overwritten"
    )
    parser.add_argument("--k", type=int, default=5)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--baseline", action="store_true", help="Character bigrams, NOT embeddings")
    source.add_argument("--run", type=Path, help="Explicit candidate or reranked rankings")
    args = parser.parse_args(argv)
    created_identity = None
    try:
        dataset = load_dataset(args.dataset)
        run = lexical_baseline(dataset, args.k) if args.baseline else load_run(args.run)
        report = score(dataset, run, args.k)
        artifact = {"run": run.model_dump(), "report": report}
        payload = json.dumps(artifact, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        with args.output.open("x", encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            created_identity = (info.st_dev, info.st_ino)
            handle.write(payload)
    except (OSError, ValueError):
        if created_identity is not None:
            try:
                info = args.output.lstat()
                if (info.st_dev, info.st_ino) == created_identity:
                    args.output.unlink()
            except OSError:
                pass
        print(
            "Evaluation failed: check inputs, IDs, spans, dataset hash and output path.",
            file=sys.stderr,
        )
        return 2
    print("Evaluation saved. Synthetic development screen only; no model is approved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
