"""Read-only verification of coordinator-owned normal PG artifacts; never starts PG."""

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core"))
from vka_core import recovery_audit as audit  # noqa: E402

base = Path("/private/tmp/vka-dev027-ln9l7i4v")
main_report = json.loads((ROOT / "evals/recovery-audit-v1/main-normal-pg.json").read_text())
snapshots = {
    name: audit.read_snapshot(base / filename)
    for name, filename in {
        "reference": "reference.json",
        "before": "restored-before.json",
        "after": "restored-after.json",
    }.items()
}
before = audit.compare(snapshots["reference"], snapshots["before"])
after = audit.compare(snapshots["reference"], snapshots["after"])
assert before == main_report["comparison_before"]
assert after == main_report["comparison_after_deletion_replay"]
assert before == json.loads((base / "comparison-before.json").read_text())
assert after == json.loads((base / "comparison-after.json").read_text())
assert before["differences"]["deletions"]["missing_in_restored"] == [["target"]]
assert not any(after["differences"]["deletions"].values())
assert not any(after["differences"]["topics"].values())
assert len(after["differences"]["operations"]["changed"]) == 1
assert after["differences"]["operations"]["changed"][0]["reference"]["actual_microusd"] == 4
assert after["differences"]["operations"]["changed"][0]["restored"]["actual_microusd"] is None
assert snapshots["before"]["tables"]["months"] == snapshots["after"]["tables"]["months"]
assert snapshots["after"]["tables"]["months"] == [{"month": "2026-11", "spent": 0, "reserved": 40}]
assert before["unresolved"]["restored"] == after["unresolved"]["restored"]
assert len(after["unresolved"]["restored"]) == 2
assert all(row["reserved_microusd"] == 20 for row in after["unresolved"]["restored"])
for comparison in (before, after):
    assert comparison["safe_to_resume"] is False
    assert comparison["modifies_restore_hold"] is False
    assert comparison["external_verification_required"] is True
    assert comparison["consistency_issues"] == {"reference": [], "restored": []}
assert json.loads((base / "restored/local.json").read_text())["restore_hold"] is True
assert not any(
    (base / name / "pgdata/postmaster.pid").exists() for name in ("original", "restored")
)
hashes = {}
for path in [
    *(
        base / name
        for name in (
            "reference.json",
            "restored-before.json",
            "restored-after.json",
            "comparison-before.json",
            "comparison-after.json",
        )
    ),
    ROOT / "evals/recovery-audit-v1/main-normal-pg.py",
    ROOT / "evals/recovery-audit-v1/main-normal-pg.json",
    ROOT / "packages/core/vka_core/recovery_audit.py",
]:
    raw = path.read_bytes()
    hashes[str(path)] = hashlib.sha256(raw).hexdigest()
    if path.parent == base:
        assert path.stat().st_mode & 0o777 == 0o600
        for marker in (
            b"SYNTHETIC_PRIVATE",
            b"dispatch_token",
            b"api.deepseek.com",
            b"synthetic-model",
        ):
            assert marker not in raw
print(
    json.dumps(
        {
            "status": "passed",
            "source": "read_only_main_artifacts_not_independent_pg_run",
            "comparisons_recomputed_exactly": True,
            "restore_unknown_reserved_total": 40,
            "deletion_gap_removed_financial_gap_retained": True,
            "hold_preserved": True,
            "owned_pid_files_absent": True,
            "artifact_modes": "0600",
            "private_markers_absent": True,
            "sha256": hashes,
        },
        indent=2,
    )
)
