"""Recompute archived synthetic projections without PG or machine-local roots."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core"))
from vka_core import recovery_audit as audit  # noqa: E402

base = Path(__file__).resolve().parent / "synthetic-projections"
reference = audit.read_snapshot(base / "reference.json")
for phase in ("before", "after"):
    actual = audit.compare(reference, audit.read_snapshot(base / f"restored-{phase}.json"))
    expected = json.loads((base / f"comparison-{phase}.json").read_text())
    assert actual == expected
    assert actual["safe_to_resume"] is False
    assert actual["modifies_restore_hold"] is False
print(json.dumps({"status": "passed", "archived_comparisons_equal": 2, "services_started": 0}))
