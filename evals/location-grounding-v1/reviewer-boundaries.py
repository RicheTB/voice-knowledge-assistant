"""DEV038 new, offline reviewer probes only. Never imports any existing test suite."""

import hashlib
import json
import sys
from pathlib import Path

from vka_core.chat_contracts import assess_evidence, build_prompt, validate_answer

ROOT = Path(__file__).resolve().parents[2]
WATCH = [
    "packages/core/vka_core/location_grounding.py",
    "packages/core/vka_core/chat_contracts.py",
    "packages/core/vka_core/grounded_chat.py",
    "packages/core/vka_core/authorized_chat.py",
    "packages/core/vka_core/chat_store.py",
    "packages/core/vka_core/chat_stream.py",
    "packages/core/vka_core/research.py",
    "packages/core/vka_core/chat_sql/002_chat_events.sql",
    "apps/api/vka_api/chat_models.py",
    "apps/api/vka_api/chat_routes.py",
    "apps/client/src/chat-contracts.ts",
    "apps/client/src/chat-stream.ts",
    "apps/client/src/ChatPanel.tsx",
]


def hashes():
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in WATCH}


def row(key, text):
    return dict(chunk_id=key * 64, source_id="synthetic-" + key,
                version_sha256="e" * 64, start=0, end=len(text), text=text)


def classify(answer, rows, cited):
    prompt = build_prompt("请核对场馆地点。", {"revision": 0}, rows)
    raw = json.dumps(dict(status="answered", answer=answer, citations=[
        {"chunk_id": rows[index]["chunk_id"], "quote": quote}
        for index, quote in cited
    ]), ensure_ascii=False)
    validated = validate_answer(raw, prompt)
    return assess_evidence(validated, len(prompt.evidence), evidence=prompt.evidence)


def main():
    before = hashes()
    cases = [
        ("cross_chunk_uncited_match", "青禾馆位于北城。",
         [row("a", "青禾馆周一开放。"), row("b", "青禾馆位于北城。")],
         [(0, "青禾馆周一开放。")]),
        ("second_location_uncited", "青禾馆位于北城。白榆馆地处南城。",
         [row("a", "青禾馆位于北城。"), row("b", "白榆馆地处南城。")],
         [(0, "青禾馆位于北城。")]),
        ("multi_sentence_reported_rumour", "青禾馆位于北城。",
         [row("a", "核查公告：以下是待核实传言：“前一段待核实。青禾馆位于北城。”公告未确认上述传言。")],
         [(0, "青禾馆位于北城。")]),
    ]
    results = []
    for name, answer, rows, cited in cases:
        result = classify(answer, rows, cited)
        passed = result["evidence_assessment"]["outcome"] == "location_unverified"
        results.append(dict(name=name, expected="location_unverified", passed=passed,
                            input=dict(answer=answer, evidence=rows, cited=cited), actual=result))
        print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    report = dict(scope="three new offline semantic probes; no old suites", hashes_before=before,
                  hashes_after=hashes(), cases=results)
    report["stable"] = report["hashes_before"] == report["hashes_after"]
    (Path(__file__).with_name("reviewer-boundaries.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return 0 if all(item["passed"] for item in results) and report["stable"] else 1


if __name__ == "__main__":
    sys.exit(main())
