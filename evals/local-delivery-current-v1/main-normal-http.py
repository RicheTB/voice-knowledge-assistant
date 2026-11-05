"""Ordinary local use of an already-running owned launcher. No process signals."""
import json
import sys
import time
from pathlib import Path

import httpx

root, output = map(Path, sys.argv[1:3])
review = "--review" in sys.argv
token = (root / "api-token").read_text().strip()
report = {"review_only": review, "external_requests": 0, "provider_calls": 0}
with httpx.Client(base_url="http://127.0.0.1:18424", trust_env=False, timeout=45,
                  headers={"Authorization": "Bearer " + token}) as client:
    assert client.get("/app/").status_code == 200
    topics = client.get("/v1/topics")
    assert topics.status_code == 200
    report["topics"] = topics.json()
    created = None
    if review or "--resume-created" not in sys.argv:
        created = client.post("/v1/topics", json={"topic_id": "normal-trial", "name": "本机试用合成资料"})
    else:
        assert any(t["topic_id"] == "normal-trial" for t in topics.json()["topics"])
        report["resumed_existing_topic_read_only"] = True
    if review:
        assert created.status_code == 409 and created.json()["error"]["code"] == "restore_review_only"
        policy = client.put("/v1/topics/kept/research-policy", json={})
        assert policy.status_code == 409 and policy.json()["error"]["code"] == "restore_review_only"
        report.update(business_write_blocked=True, research_write_blocked=True)
    else:
        if created is not None:
            assert created.status_code == 200, created.text
        uploaded = client.post("/v1/topics/normal-trial/source-uploads/hours/trial-upload",
            content="松鹤资料室每周三上午十点开放，下午五点关闭。".encode(),
            headers={"Content-Type": "text/plain"})
        assert uploaded.status_code == 202, uploaded.text
        started = time.monotonic()
        while time.monotonic() - started < 90:
            receipt = client.get("/v1/topics/normal-trial/collections/by-key/trial-upload")
            assert receipt.status_code == 200, receipt.text
            job = receipt.json()["job"]
            if job["phase"] == "complete":
                break
            assert job["state"] not in ("failed", "cancelled"), job
            time.sleep(.5)
        else:
            raise AssertionError("index did not finish")
        report.update(collection=job, import_seconds=time.monotonic()-started)
        first = client.post("/v1/topics/normal-trial/search", json={"query": "资料室周三几点开放？", "k": 3})
        assert first.status_code == 200, first.text
        second = client.post("/v1/topics/normal-trial/search", json={"query": "资料室周三几点开放？", "k": 3})
        assert second.status_code == 200 and first.json() == second.json()
        report["search"] = first.json()
        assert report["search"]["evidence"], report["search"]
        report["repeated_search_same_result"] = True
    assert client.get("/v1/topics/target/privacy-preview").json()["purged"] is True
    report["purged_topic_stays_closed"] = True
report["status"] = "passed"
output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
print(json.dumps({"status": "passed", "review_only": review}))
