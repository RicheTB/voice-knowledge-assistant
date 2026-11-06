"""Check topic paths and source visibility in a private temporary PG trial."""

import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).with_name("trial-smoke.json")


def verify(client):
    topic = "/v1/topics/synthetic-chat"

    def explore(path, entity, direction):
        res = client.post(
            path + "/relations/explore", json={"entity": entity, "direction": direction}
        )
        res.raise_for_status()
        view = res.json()
        citations = {row["chunk_id"]: row for row in view["evidence"]}
        assert set(citations) == {e["chunk_id"] for e in view["edges"]}
        for edge in view["edges"]:
            row = citations[edge["chunk_id"]]
            assert (
                row["source_id"] == edge["source_id"]
                and row["version_sha256"] == edge["version_sha256"]
            )
            assert (
                row["text"][edge["start"] - row["start"] : edge["end"] - row["start"]]
                == edge["quote"]
            )
        return view

    def upload(path, source, key, text):
        res = client.post(
            path + f"/source-uploads/{source}/{key}",
            content=text.encode(),
            headers={"Content-Type": "text/plain"},
        )
        res.raise_for_status()
        for _ in range(100):
            job = client.get(path + "/collections/by-key/" + key).json()["job"]
            if job["phase"] == "complete":
                return
            if job["phase"] not in {"queued", "running", "index_queued", "index_running"}:
                raise ValueError(job["phase"])
            time.sleep(0.25)
        raise ValueError("index did not finish")

    seed = explore(topic, "青岚资料室", "outgoing")
    assert seed["paths"] == [[0, 1]]
    back = explore(topic, "合成城市", "incoming")
    assert len(back["edges"]) == 2 and back["paths"] == [[1, 0]]
    upload(topic, "extra", "add-extra", "【关系：合成城市｜归属｜示例省】")
    cross = explore(topic, "示例省", "incoming")
    assert len(cross["paths"]) == 1
    a, b = cross["paths"][0]
    assert cross["edges"][a]["source_id"] != cross["edges"][b]["source_id"]
    old_hash = cross["edges"][b]["version_sha256"]
    upload(topic, "extra", "replace-extra", "【关系：合成城市｜归属｜新省】")
    assert not explore(topic, "示例省", "incoming")["edges"]
    updated = explore(topic, "新省", "incoming")
    assert len(updated["paths"]) == 1
    new_hash = next(
        row["version_sha256"] for row in updated["evidence"] if row["source_id"] == "extra"
    )
    assert old_hash != new_hash

    other = "isolated-scope"
    client.post("/v1/topics", json={"topic_id": other, "name": "另一个合成主题"}).raise_for_status()
    upload("/v1/topics/" + other, "private", "other-page", "【关系：青岚资料室｜参考｜隔离样例】")
    assert not explore(topic, "隔离样例", "incoming")["edges"]
    assert len(explore("/v1/topics/" + other, "隔离样例", "incoming")["edges"]) == 1

    removal = client.post(
        topic + "/sources/extra/remove", json={"expected_version_sha256": new_hash}
    )
    removal.raise_for_status()
    for _ in range(100):
        receipt = client.get(
            topic + "/sources/extra/removal", params={"version_sha256": new_hash}
        ).json()
        if receipt.get("index_state") == "ready":
            break
        if receipt.get("index_state") != "rebuilding":
            raise ValueError(receipt.get("index_state"))
        time.sleep(0.25)
    else:
        raise ValueError("removal rebuild did not finish")
    assert not explore(topic, "新省", "incoming")["evidence"]
    return {
        "seed_paths_out": 1,
        "seed_paths_in": 1,
        "cross_source_path": True,
        "updated_version_replaced": True,
        "removed_source_absent": True,
        "other_topic_isolated": True,
        "requires_vector_search": False,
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
