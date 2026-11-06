"""Run the normal synthetic trial, then check two hops and actual index invalidation."""

import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).with_name("trial-smoke.json")


def check(client, path, search):
    snapshot = {
        k: search["snapshot"][k] for k in ("generation_id", "data_revision", "index_revision")
    }
    body = {"snapshot": snapshot, "chunk_ids": [e["chunk_id"] for e in search["evidence"]]}
    response = client.post(path + "/evidence/relations", json=body)
    response.raise_for_status()
    view = response.json()
    candidates = {e["chunk_id"]: e for e in search["evidence"]}
    for edge in view["edges"]:
        row = candidates[edge["chunk_id"]]
        assert (
            edge["source_id"] == row["source_id"]
            and edge["version_sha256"] == row["version_sha256"]
        )
        assert (
            edge["quote"] == row["text"][edge["start"] - row["start"] : edge["end"] - row["start"]]
        )
    return body, view


def verify(client):
    path = "/v1/topics/synthetic-chat"

    def search():
        r = client.post(path + "/search", json={"query": "青岚资料室的位置", "k": 10})
        r.raise_for_status()
        return r.json()

    body, view = check(client, path, search())
    assert [(e["subject"], e["object"]) for e in view["edges"]] == [
        ("青岚资料室", "书林路"),
        ("书林路", "合成城市"),
    ]
    assert view["paths"] == [[0, 1]]
    upload = client.post(
        path + "/source-uploads/extra-relation/new-relation",
        headers={"Content-Type": "text/plain"},
        content="模拟补充。\n【关系：合成城市｜归属｜示例省】".encode(),
    )
    upload.raise_for_status()
    for _ in range(100):
        job = client.get(path + "/collections/by-key/new-relation").json()["job"]
        if job["phase"] == "complete":
            break
        if job["phase"] not in {"queued", "running", "index_queued", "index_running"}:
            raise ValueError(job["phase"])
        time.sleep(0.25)
    else:
        raise ValueError("index did not finish")
    stale = client.post(path + "/evidence/relations", json=body)
    assert stale.status_code == 409 and stale.json() == {"error": {"code": "snapshot_changed"}}
    _, fresh = check(client, path, search())
    assert len(fresh["edges"]) == 3 and len(fresh["paths"]) == 2
    return {
        "seed_edges": 2,
        "seed_paths": 1,
        "stale_status": 409,
        "fresh_edges": 3,
        "fresh_paths": 2,
        "cross_source_paths": sum(
            fresh["edges"][a]["source_id"] != fresh["edges"][b]["source_id"]
            for a, b in fresh["paths"]
        ),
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
    assert result["cross_source_paths"] == 1
    REPORT.write_text(json.dumps(result, indent=2) + "\n")
    print(result)


if __name__ == "__main__":
    main()
