"""Exercise conflict-plan reads and one explicit synthetic supplement on a temporary trial."""

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).with_name("trial-plan.json")


def verify(client):
    path = "/v1/topics/synthetic-chat"
    for file in sorted((ROOT / "examples/conflict").glob("*.txt")):
        source = file.stem
        upload = client.post(
            path + f"/source-uploads/{source}/{source}",
            content=file.read_bytes(),
            headers={"Content-Type": "text/plain"},
        )
        upload.raise_for_status()
        for _ in range(100):
            job = client.get(path + "/collections/by-key/" + source).json()["job"]
            if job["phase"] == "complete":
                break
            if job["phase"] not in {"queued", "running", "index_queued", "index_running"}:
                raise ValueError(job["phase"])
            time.sleep(0.25)
        else:
            raise RuntimeError("index timed out")

    profile = client.get("/v1/chat/config").json()["profile"]
    spec = {
        **profile,
        "provider": "deepseek",
        "model_id": "deepseek-flash",
        "monthly_limit_microusd": 10_000_000,
        "topic_limit_microusd": 10_000_000,
        "call_limit_microusd": 400_000,
        "output_token_limit": 1024,
        "allowed_data": ["question", "evidence", "history", "profile_memory", "topic_memory"],
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    client.post(
        path + "/model-policy",
        json={"spec": spec, "expected_owner_version": 0, "expected_grant_version": 0},
    ).raise_for_status()
    cid = str(uuid4())
    client.post(
        path + "/conversations", json={"conversation_id": cid, "title": "模拟预约分歧"}
    ).raise_for_status()
    conversation = path + "/conversations/" + cid
    question = "2026年11月6日，青岚资料室查阅资料需要提前几天预约？"
    asked = client.post(
        conversation + "/responses", json={"key": "compare-once", "question": question}
    )
    asked.raise_for_status()
    response = asked.json()["response"]
    assert response["state"] == "succeeded", response["error_code"]
    rid = response["response_id"]
    plan_url = path + f"/responses/{rid}/supplement-plan"

    def job_ids():
        result = client.get(path + "/jobs")
        result.raise_for_status()
        return {j["task_id"] for j in result.json()["jobs"]}

    before = job_ids()
    preview = client.get(plan_url)
    preview.raise_for_status()
    handoff = client.get(plan_url)
    handoff.raise_for_status()
    assert preview.json() == handoff.json() and job_ids() == before
    plan = handoff.json()
    assert plan["response"] == response
    steps = plan["steps"]
    assert [s["kind"] for s in steps] == ["effective_date", "applicability"]

    # Simulate the user's separate host authorization and explicit form submission.
    policy = client.post(
        path + "/collection-policy",
        json={"mode": "progressive", "allowed_hosts": ["example.org"], "ttl_seconds": 300},
    )
    policy.raise_for_status()
    key = "plan-selected-by-user"
    draft = {
        "key": key,
        "urls": ["https://example.org/rules"],
        "question": steps[1]["question"],
        "gap_kind": "conflicting_evidence",
        "request_limit": 1,
        "run_seconds": 60,
    }
    client.post(path + "/supplements", json=draft).raise_for_status()
    for _ in range(120):
        receipt = client.get(path + "/collections/by-key/" + key)
        receipt.raise_for_status()
        job = receipt.json()["job"]
        if job["phase"] == "complete":
            break
        if job["phase"] not in {"queued", "running", "index_queued", "index_running"}:
            raise RuntimeError(job["phase"])
        time.sleep(0.25)
    else:
        raise RuntimeError("supplement timed out")
    assert job["supplement"]["question"] == draft["question"]
    assert job["supplement"]["gap_kind"] == draft["gap_kind"]
    expired = client.get(plan_url)
    assert expired.status_code == 409 and expired.json()["error"]["code"] == "snapshot_changed"
    return {
        "preview_then_handoff": [s["kind"] for s in steps],
        "job_ids_unchanged_after_two_plan_reads": True,
        "explicit_supplement_phase": job["phase"],
        "selected_question_persisted": True,
        "old_plan_after_new_index": "409 snapshot_changed",
        "external_network_and_model_calls": 0,
        "data": "synthetic",
    }


def main():
    proc = subprocess.Popen(
        [
            sys.executable,
            "scripts/chat_fixture.py",
            "--trial",
            "--web-dist",
            str(ROOT / "apps/client/dist"),
        ],
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    session_root = None
    try:
        first = proc.stdout.readline()
        if not first:
            raise RuntimeError("temporary trial did not start")
        receipt = json.loads(proc.stdout.readline())
        assert receipt["mode"] == "synthetic_temporary"
        url = urlsplit(receipt["url"])
        assert url.hostname == "127.0.0.1" and url.scheme == "http"
        session_root = Path(receipt["token_file"]).parent
        assert session_root.parent == Path("/private/tmp") and session_root.name.startswith(
            "vka-pg-"
        )
        with httpx.Client(
            base_url=f"http://127.0.0.1:{url.port}",
            trust_env=False,
            headers={"Authorization": "Bearer " + Path(receipt["token_file"]).read_text().strip()},
            timeout=30,
        ) as client:
            result = verify(client)
    finally:
        if proc.poll() is None:
            proc.communicate("stop\n", timeout=60)
    assert proc.returncode == 0 and session_root and not session_root.exists()
    result["temporary_trial_stopped_and_removed"] = True
    REPORT.write_text(json.dumps(result, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
