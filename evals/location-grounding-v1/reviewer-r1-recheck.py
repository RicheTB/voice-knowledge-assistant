"""Only the original failed R1 and one full-attribution control. No old suites."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("reviewer_helpers", HERE / "reviewer-boundaries.py")
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)  # Its main() is guarded; no previous probe runs.


def preserved_hashes():
    baseline = json.loads((HERE / "reviewer-artifact-hashes.json").read_text())["sha256"]
    actual = {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in baseline}
    return dict(expected=baseline, actual=actual, unchanged=baseline == actual)


def main():
    before = helpers.hashes()
    original = json.loads((HERE / "reviewer-boundaries.json").read_text())
    r1 = next(case for case in original["cases"] if case["name"] == "multi_sentence_reported_rumour")
    fixture = r1["input"]
    rows = fixture["evidence"]
    full = rows[0]["text"]
    checks = [
        ("original_R1_exact_input", fixture["answer"], fixture["cited"], "location_unverified"),
        ("full_attribution_control", full, [(0, full)], "citations_validated"),
    ]
    results = []
    for name, answer, cited, expected in checks:
        result = helpers.classify(answer, rows, cited)
        passed = result["evidence_assessment"] == {"outcome": expected, "provided_count": 1}
        if expected == "location_unverified":
            from vka_core.chat_contracts import INSUFFICIENT_ANSWERS
            passed &= (result["status"] == "insufficient_evidence" and result["citations"] == []
                       and result["answer"] == INSUFFICIENT_ANSWERS[expected])
        else:
            passed &= (result["status"] == "answered" and result["answer"] == full
                       and len(result["citations"]) == 1
                       and result["citations"][0]["quote"] == full
                       and result["citations"][0]["start"] == 0
                       and result["citations"][0]["end"] == len(full))
        record = dict(name=name, expected=expected, passed=bool(passed),
                      input=dict(answer=answer, evidence=rows, cited=cited), actual=result)
        results.append(record)
        print(json.dumps(record, ensure_ascii=False), flush=True)
    after = helpers.hashes()
    report = dict(runtime=sys.version, cases=results, hashes_before=before, hashes_after=after,
                  stable=before == after, original_artifacts=preserved_hashes())
    report["passed"] = (all(case["passed"] for case in results) and report["stable"]
                        and report["original_artifacts"]["unchanged"])
    (HERE / "reviewer-r1-recheck.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"passed": report["passed"], "cases": len(results),
                      "stable": report["stable"],
                      "original_artifacts_unchanged": report["original_artifacts"]["unchanged"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
