"""Coordinator-only normal retained trial round trip with synthetic data."""

import hashlib
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from vka_core.billing import BillingRepository

REPO = Path(__file__).resolve().parents[2]
OUT = Path(__file__).with_name("main-normal-reopen-fixed.json")
os.umask(0o077)
base = Path(tempfile.mkdtemp(prefix="vka-dev030-", dir="/private/tmp"))
(base / "OWNED_SYNTHETIC_DEV030").touch(mode=0o600)
root = base / "workspace"
report = {"owned_base": str(base), "workspace": str(root), "external_business_calls": 0, "cycles": []}
process = None
lines = None


def wait_record(predicate, seconds=30):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            if process.poll() is not None:
                raise RuntimeError("trial exited before expected receipt")
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if predicate(value):
            return value
    raise RuntimeError("receipt wait deadline")


def start(create):
    global process, lines
    command = [sys.executable, "-I", str(REPO / "scripts/try_mvp.py"), "--workspace", str(root)]
    if create:
        command += ["--create-workspace"]
    lines = queue.Queue()
    error_log = (base / ("first-stderr.log" if create else "second-stderr.log")).open("w")
    process = subprocess.Popen(command, cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=error_log, text=True, bufsize=1)

    def collect():
        for line in process.stdout:
            lines.put(line)

    threading.Thread(target=collect, daemon=True).start()
    ready = wait_record(lambda r: r.get("mode") == "synthetic_persistent", 60)
    assert ready["data_deleted_on_exit"] is False
    control = json.loads((root / "control.json").read_text())
    origin = control["url"].split("/app/")[0]
    client = httpx.Client(base_url=origin, headers={"Authorization": "Bearer " + control["token"]},
                          trust_env=False, timeout=40)
    html = client.get("/app/")
    assert html.status_code == 200 and "模拟模式 · 本机保留" in html.text
    assert "临时数据" not in html.text
    return client, control


def stop():
    process.stdin.write("status\n")
    process.stdin.flush()
    status = wait_record(lambda r: "calls" in r)
    process.stdin.write("stop\n")
    process.stdin.flush()
    exit_code = process.wait(timeout=45)
    assert exit_code == 0 and status["worker_failed"] is False
    assert root.is_dir() and not (root / "pgdata/postmaster.pid").exists()
    assert json.loads((root / "trial.json").read_text())["state"] == "stopped"
    return {"exit_code": exit_code, "retained": True, "pg_stopped": True,
            "calls_this_run": status["calls"], "worker_failed": status["worker_failed"],
            "ledger": status["ledger"]}


def api(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    if response.status_code not in (200, 201, 202):
        raise RuntimeError(f"synthetic API {path} failed {response.status_code}: {response.text[:300]}")
    return response.json()


def facts(dsn):
    statements = {
        "raw": "SELECT encode(sha256(raw),'hex'),octet_length(raw) FROM vka_source.artifacts ORDER BY sha256",
        "messages": "SELECT conversation_id::text,seq,role,text FROM vka_chat.messages ORDER BY conversation_id,seq",
        "memories": "SELECT scope_key,key,version,value,deleted FROM vka_chat.memory_versions ORDER BY scope_key,key,version",
        "operations": "SELECT operation_id::text,state,reserved_microusd,actual_microusd FROM vka_billing.operations ORDER BY operation_id",
    }
    with psycopg.connect(dsn) as conn:
        rows = {name: conn.execute(sql).fetchall() for name, sql in statements.items()}
    assert len(rows["raw"]) == 1 and len(rows["messages"]) == 3 and len(rows["memories"]) == 1
    assert sorted(r[1] for r in rows["operations"]) == ["settled", "unknown"]
    return {name: {"rows": len(values), "sha256": hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()} for name, values in rows.items()}


try:
    client, first_control = start(True)
    prefix = "/v1/topics/synthetic-chat"
    raw = "这是持久模拟工作区的合成资料。测试编号留存三十。".encode()
    upload = api(client, "POST", prefix + "/source-uploads/retained-source/retained-upload",
                 content=raw, headers={"Content-Type": "text/plain"})
    until = time.monotonic() + 35
    while True:
        receipt = api(client, "GET", prefix + "/collections/by-key/retained-upload")["job"]
        if receipt["phase"] == "complete":
            break
        if time.monotonic() > until:
            raise RuntimeError("synthetic upload index not completed")
        time.sleep(0.2)
    config = api(client, "GET", "/v1/chat/config")
    profile = config["profile"]
    spec = dict(profile, provider="deepseek", model_id=config["model_id"],
                monthly_limit_microusd=2000000, topic_limit_microusd=1000000,
                call_limit_microusd=500000, output_token_limit=config["max_output_tokens"],
                allowed_data=["question", "evidence", "history", "profile_memory"],
                expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat())
    api(client, "POST", prefix + "/model-policy", json={"spec": spec, "expected_owner_version": 0, "expected_grant_version": 0})
    memory = api(client, "POST", "/v1/memories", json={"topic_id": None, "key": "retained-format", "value": "请用简体中文，合成偏好", "expected_version": 0})
    cid = str(uuid4())
    api(client, "POST", prefix + "/conversations", json={"conversation_id": cid, "title": "正常重启保留的合成会话"})
    chat = prefix + "/conversations/" + cid
    answer = api(client, "POST", chat + "/responses", json={"key": "retained-answer", "question": "资料室在哪里？"})
    until = time.monotonic() + 35
    while True:
        answer = api(client, "GET", chat + "/responses/by-key", params={"key": "retained-answer"})
        if answer["response"]["state"] == "succeeded":
            break
        if time.monotonic() > until:
            raise RuntimeError("synthetic answer not completed")
        time.sleep(0.2)
    before = {"topics": api(client, "GET", "/v1/topics"), "sources": api(client, "GET", prefix + "/sources"),
              "history": api(client, "GET", chat + "/history"), "memories": api(client, "GET", "/v1/memories"),
              "answer": answer, "upload": receipt}
    # Construct a marked synthetic unknown without making a provider request.
    billing = BillingRepository(first_control["dsn"])
    unknown_cid = str(uuid4())
    billing.create_conversation("fixture", "synthetic-chat", unknown_cid, "合成未知费用保留")
    begun = billing.begin("fixture", "synthetic-chat", unknown_cid, "retained-unknown", "合成未知问题", str(uuid4()))
    admitted = billing.admit(owner="fixture", topic="synthetic-chat", response_id=begun["response"]["response_id"],
        token=begun["token"], snapshot=answer["response"]["result"]["snapshot"], context_revision=billing.context("fixture", "synthetic-chat", unknown_cid)["revision"],
        grant_version=1, model_id=config["model_id"], payload_sha256="b" * 64, data_kinds=["question"],
        input_tokens_bound=10, output_tokens_bound=5)
    billing.mark_unknown("fixture", admitted["operation"]["operation_id"], admitted["dispatch_token"])
    before["policy"] = api(client, "GET", prefix + "/model-policy")
    before["operations"] = api(client, "GET", prefix + "/model-operations")
    before["facts"] = facts(first_control["dsn"])
    report["cycles"].append(stop())
    client.close()
    client, second_control = start(False)
    assert second_control["token"] != first_control["token"]
    assert client.get("/v1/topics", headers={"Authorization": "Bearer " + first_control["token"]}).status_code == 401
    after = {"topics": api(client, "GET", "/v1/topics"), "sources": api(client, "GET", prefix + "/sources"),
             "history": api(client, "GET", chat + "/history"), "memories": api(client, "GET", "/v1/memories"),
             "answer": api(client, "GET", chat + "/responses/by-key", params={"key": "retained-answer"}),
             "upload": api(client, "GET", prefix + "/collections/by-key/retained-upload")["job"],
             "policy": api(client, "GET", prefix + "/model-policy"),
             "operations": api(client, "GET", prefix + "/model-operations"), "facts": facts(second_control["dsn"])}
    assert before == after, "synthetic state changed across normal restart"
    report["cycles"].append(stop())
    client.close()
    assert report["cycles"][0]["calls_this_run"] == 1 and report["cycles"][1]["calls_this_run"] == 0
    report.update(status="passed", preserved=list(before), facts=after["facts"], token_rotated=True,
                  old_token_rejected=True, no_repeat_generation_on_resume=True,
                  source_raw_sha256=hashlib.sha256(raw).hexdigest(), source_raw_bytes=len(raw),
                  runtime_sha256={p: hashlib.sha256((REPO/p).read_bytes()).hexdigest() for p in (
                      "scripts/chat_fixture.py", "scripts/trial_workspace.py", "scripts/try_mvp.py", "scripts/trial_support.py")})
except Exception as exc:
    report.update(status="failed", error_type=type(exc).__name__)
    (base / "private-failure.txt").write_text(traceback.format_exc())
    if process is not None and process.poll() is None:
        process.stdin.write("stop\n")
        process.stdin.flush()
        report["cleanup_normal_exit"] = process.wait(timeout=45)
    raise
finally:
    report["owned_pg_stopped"] = not (root / "pgdata/postmaster.pid").exists()
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "owned_base": str(base), "report": str(OUT)}), flush=True)
