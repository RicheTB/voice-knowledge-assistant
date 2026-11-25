import importlib.util
import math
import sys
from pathlib import Path

import pytest


def _load_ranked_diagnostics():
    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    script_path = Path(scripts_dir) / "hybrid_quality.py"
    spec = importlib.util.spec_from_file_location("_vka_dev053_hybrid_quality", script_path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, scripts_dir)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(scripts_dir)
    return module._ranked_diagnostics


_ranked_diagnostics = _load_ranked_diagnostics()


def test_ranked_diagnostics_keep_order_and_label_ids_without_confidence_claims():
    hits = [
        {"chunk_id": "a", "score": 0.91},
        {"chunk_id": "b", "score": 0.42},
    ]

    assert _ranked_diagnostics(hits, {"a": "doc-p1", "b": "doc-p2"}) == [
        {"evidence_id": "doc-p1", "rank": 1, "score": 0.91},
        {"evidence_id": "doc-p2", "rank": 2, "score": 0.42},
    ]


@pytest.mark.parametrize("score", [math.nan, math.inf, -math.inf, "0.4", True])
def test_ranked_diagnostics_reject_non_finite_or_non_numeric_scores(score):
    with pytest.raises(ValueError, match="invalid ranked candidate diagnostic"):
        _ranked_diagnostics([{"chunk_id": "a", "score": score}], {"a": "doc-p1"})


def test_ranked_diagnostics_reject_unknown_evidence_ids():
    with pytest.raises(ValueError, match="invalid ranked candidate diagnostic"):
        _ranked_diagnostics([{"chunk_id": "a", "score": 0.4}], {})


def test_ranked_diagnostics_are_bounded_to_top_ten():
    hits = [{"chunk_id": str(index), "score": 1 / (index + 1)} for index in range(12)]
    keys = {str(index): f"doc-p{index}" for index in range(12)}

    result = _ranked_diagnostics(hits, keys)

    assert len(result) == 10
    assert result[0]["rank"] == 1
    assert result[-1]["rank"] == 10
