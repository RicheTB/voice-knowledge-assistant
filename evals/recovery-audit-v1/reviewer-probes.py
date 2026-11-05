"""Independent offline DEV027 probes. No services, signals, or external calls."""

import copy
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core"))
from vka_core import recovery_audit as audit  # noqa: E402

NOW = "2026-11-06T00:00:00+00:00"


def uid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


def seal(value):
    value = copy.deepcopy(value)
    value.pop("sha256", None)
    value["sha256"] = hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()
    return value


def fixture():
    return seal(
        {
            "format": "vka-recovery-state-v1",
            "owner_id": "local",
            "instance_id": uid(1),
            "captured_at": NOW,
            "tables": {
                "accounts": [{"version": 1, "monthly_limit_microusd": 1000, "frozen": False}],
                "months": [{"month": "2026-11", "spent": 0, "reserved": 50}],
                "grants": [
                    {
                        "topic_id": "a",
                        "version": 1,
                        "active": False,
                        "expires_at": NOW,
                        "spent": 0,
                        "reserved": 50,
                        "spec_sha256": "a" * 64,
                    }
                ],
                "operations": [
                    {
                        "operation_id": uid(2),
                        "topic_id": "a",
                        "response_id": uid(3),
                        "month": "2026-11",
                        "grant_version": 1,
                        "spec_sha256": "a" * 64,
                        "input_tokens_bound": 100,
                        "output_tokens_bound": 10,
                        "reserved_microusd": 50,
                        "state": "unknown",
                        "input_tokens": None,
                        "output_tokens": None,
                        "actual_microusd": None,
                        "overrun": False,
                        "created_at": NOW,
                        "updated_at": NOW,
                        "deadline_at": NOW,
                    }
                ],
                "receipts": [],
                "deletions": [],
                "topics": [{"topic_id": "a", "privacy_purged": False}],
            },
        }
    )


results = {}


def inspect(name, value):
    value = seal(value)
    try:
        report = audit.compare(value, value)
    except ValueError:
        results[name] = {"rejected": True}
        return
    results[name] = {
        "rejected": False,
        "equal_projection": report["equal_projection"],
        "consistency_issues": report["consistency_issues"],
        "safe_to_resume": report["safe_to_resume"],
    }
    assert report["safe_to_resume"] is False


inspect("valid_unknown_control", fixture())
value = fixture()
op = copy.deepcopy(value["tables"]["operations"][0])
op["operation_id"] = uid(4)
value["tables"]["operations"].append(op)
for table in ("months", "grants"):
    value["tables"][table][0]["reserved"] = 100
inspect("duplicate_response_id", value)

value = fixture()
value["tables"]["topics"] = [{"topic_id": t, "privacy_purged": True} for t in ("a", "b")]
value["tables"]["deletions"] = [
    {"topic_id": t, "request_key": uid(5), "purged_at": NOW} for t in ("a", "b")
]
inspect("duplicate_deletion_request_key", value)

value = fixture()
value["tables"]["topics"] = []
inspect("grant_scope_missing", value)

value = fixture()
value["tables"]["operations"][0].update(state="released", actual_microusd=7)
for table in ("months", "grants"):
    value["tables"][table][0].update(spent=7, reserved=0)
inspect("released_but_charged", value)

value = fixture()
value["tables"]["months"][0]["reserved"] = 0
inspect("unknown_balance_gap_control", value)
assert results["unknown_balance_gap_control"]["consistency_issues"]["reference"]

# Every filesystem write is inside reviewer-*; temporary data is removed normally.
with tempfile.TemporaryDirectory(prefix="reviewer-probe-", dir=Path(__file__).parent) as raw:
    work = Path(raw).resolve()
    path = work / "snapshot.json"
    with audit.output_file(path) as write:
        write(fixture())
    assert audit.read_snapshot(path) == fixture()
    assert path.stat().st_mode & 0o777 == 0o600
    results["file_roundtrip_0600"] = "pass"

    # Force a real same-file mutation between read and the second fstat.
    original_fdopen = audit.os.fdopen

    class MutatingReader:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.file.__exit__(*args)

        def fileno(self):
            return self.file.fileno()

        def read(self, size):
            data = self.file.read(size)
            with path.open("ab") as out:
                out.write(b" ")
            return data

    audit.os.fdopen = lambda fd, mode: MutatingReader(original_fdopen(fd, mode))
    try:
        try:
            audit.read_snapshot(path)
        except ValueError:
            results["actual_input_mutation"] = "rejected"
        else:
            raise AssertionError("changed file accepted")
    finally:
        audit.os.fdopen = original_fdopen

    parent, moved, elsewhere = (work / name for name in ("parent", "moved", "elsewhere"))
    parent.mkdir()
    elsewhere.mkdir()
    with audit.output_file(parent / "output.json") as write:
        parent.rename(moved)
        parent.symlink_to(elsewhere, target_is_directory=True)
        write(fixture())
    assert (moved / "output.json").exists() and not (elsewhere / "output.json").exists()
    results["directory_replacement_pinned_fd"] = "pass"

results["core_sha256"] = hashlib.sha256(
    (ROOT / "packages/core/vka_core/recovery_audit.py").read_bytes()
).hexdigest()
print(json.dumps(results, indent=2))
