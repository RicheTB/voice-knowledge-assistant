"""Normal, sequential owned-root recovery; no signal/abnormal lifecycle probes.

Only synthetic records/vectors, no network fetch or provider. The launcher uses
already-present model assets for input verification, not answer quality claims.
Run explicitly in the authorized local environment, never sandbox initdb.
"""
import importlib.util
import json
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as Args
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("dev024_local", ROOT / "scripts/local_mvp.py")
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


def seed(dsn):
    from vka_core.authorized_chat import AuthorizedChatRepository
    from vka_core.billing import BillingRepository
    from vka_core.chat_contracts import assess_evidence
    from vka_core.import_jobs import ImportRepository, documents_from_bytes
    from vka_core.privacy import PrivacyRepository
    from vka_core.research import ResearchRepository
    from vka_core.source_extract import extract_source

    privacy = PrivacyRepository(dsn)
    for topic in ("target", "kept", "closed-before"):
        privacy.create_topic("local", topic, "合成恢复主题 " + topic)
    before = privacy.preview("local", "closed-before")
    privacy.purge("local", "closed-before", str(uuid4()), before["confirmation_sha256"],
                  "closed-before", True)
    research = ResearchRepository(dsn)
    research.set_policy("local", "target", mode="progressive", allowed_hosts=["example.org"],
                        ttl_seconds=3600)
    research.set_research_policy("local", "target", 0, enabled=True,
        urls=["https://example.org/synthetic"], max_runs=2, per_run_request_limit=3,
        total_request_limit=6, run_seconds=600, ttl_seconds=3600)
    chat = AuthorizedChatRepository(dsn)
    chat.auto_research_enabled = True
    cid = str(uuid4())
    chat.create_conversation("local", "target", cid, "合成补采恢复")
    begun = chat.begin("local", "target", cid, "synthetic-question", "合成开放时间？", str(uuid4()))
    ctx = chat.context("local", "target", cid)
    result = assess_evidence(dict(status="insufficient_evidence", citations=[]), 0)
    result.update(snapshot=None, context_revision=ctx["revision"], model_id=None,
                  usage={"input_tokens": 0, "output_tokens": 0})
    assert chat.finish("local", "target", begun["response"]["response_id"], begun["token"],
                       result, None, ctx["revision"])
    billing = BillingRepository(dsn)
    billing.put_policy("local", "target", {
        "provider": "deepseek", "model_id": "synthetic-model", "endpoint": "https://api.deepseek.com",
        "price_version": "synthetic-v1", "input_price_microusd_per_million": 1000000,
        "output_price_microusd_per_million": 2000000, "monthly_limit_microusd": 1000,
        "topic_limit_microusd": 1000, "call_limit_microusd": 1000, "input_token_limit": 1000,
        "output_token_limit": 100, "allowed_data": ["question", "evidence"],
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }, 0, 0)
    billcid = str(uuid4())
    billing.create_conversation("local", "target", billcid, "合成未知费用")
    started = billing.begin("local", "target", billcid, "unknown-seed", "合成费用", str(uuid4()))
    admitted = billing.admit(owner="local", topic="target", response_id=started["response"]["response_id"],
        token=started["token"], snapshot=None, context_revision=billing.context("local", "target", billcid)["revision"],
        grant_version=1, model_id="synthetic-model", payload_sha256="f"*64,
        data_kinds=["question"], input_tokens_bound=10, output_tokens_bound=5)
    billing.mark_unknown("local", admitted["operation"]["operation_id"], admitted["dispatch_token"])
    # No HTTP is made: use a synthetic fetched body with real source/index storage.
    task = research.claim_source("synthetic-restore-source")
    entry = research.payload(task["id"], task["lease_token"])["entries"][0]
    research.admit_request(task["id"], task["lease_token"], entry["url"])
    raw = "合成资料室周六九点开放。".encode()
    research.store_result(task["id"], task["lease_token"], entry["source_id"], raw,
        extract_source(raw, "text/plain"), original_uri=entry["url"], resolved_uri=entry["url"],
        fetched_at=datetime.now(UTC).isoformat())
    research.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(dsn)
    task = imports.claim_import("synthetic-restore-index")
    imports.publish(task["id"], task["lease_token"], [[1.0] + [0.0]*1023])
    imports.submit("local", "kept", documents_from_bytes([
        {"source_id": "kept-source", "raw": "不相关合成资料保留。".encode()}]), "kept-import")
    task = imports.claim_import("synthetic-kept-index")
    imports.publish(task["id"], task["lease_token"], [[1.0] + [0.0]*1023])


def main():
    os.umask(0o077)
    base = Path(tempfile.mkdtemp(prefix="vka-dev024-", dir="/private/tmp"))
    (base / "OWNED_SYNTHETIC_DEV024").write_text("normal sequential recovery only\n")
    original, restored, backup = (base / n for n in ("original", "restored", "backup"))
    report = {"owned_root": str(base), "provider_calls": 0, "external_fetches": 0, "stages": []}
    stage = "initialize"
    try:
        local.initialize(Args(root=original, pg_bin=Path("/opt/homebrew/opt/postgresql@17/bin"),
            redis_bin=Path("/opt/homebrew/bin/redis-server"),
            web_dist=Path("/private/tmp/vka-dev023-reviewed-dist"),
            model_root=ROOT / "models/bge-m3-5617a9f", assets=ROOT / "evals/bge-m3-cpu-v1/assets.json",
            api_port=18424))
        report["stages"].append(stage)
        stage = "seed"
        with local.locked(original), local.database(local.config(original)):
            seed(local.dsn(original))
        report["stages"].append(stage)
        stage = "backup"
        saved = local.backup(Args(root=original, output=backup))
        metadata = json.loads((backup / "manifest.json").read_text())
        for table in ("vka_privacy.topic_purges", "vka_privacy.instance", "vka_research.runs", "vka_research.policies"):
            assert metadata["inventory"][table]["rows"] == 1, table
        report.update(backup=saved, tables=len(metadata["inventory"])-1,
                      package_version=metadata["package_version"], format=metadata["format"])
        report["stages"].append(stage)
        stage = "purge_after_snapshot"
        from vka_core.privacy import PrivacyRepository
        key = str(uuid4())
        with local.locked(original), local.database(local.config(original)):
            p = PrivacyRepository(local.dsn(original))
            preview = p.preview("local", "target")
            p.purge("local", "target", key, preview["confirmation_sha256"], "target", True)
        manifest = base / "deletion-manifest.json"
        local.privacy_operation(Args(command="export-deletion", root=original, output=manifest, topic_id="target"))
        deletion = json.loads(manifest.read_text())
        report["stages"].append(stage)
        stage = "restore_new_held_root"
        report["restore"] = local.restore(Args(root=restored, backup=backup))
        with local.locked(restored), local.database(local.config(restored)), local.connect(restored) as conn:
            assert conn.execute("SELECT count(*) FROM vka_research.runs").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM vka_source.artifacts").fetchone() == (1,)
            before = conn.execute("SELECT state,reserved_microusd FROM vka_billing.operations").fetchall()
            assert before == [("unknown", 20)]
        report["stages"].append(stage)
        stage = "replay_later_deletion"
        replay = base / "replay-receipt.json"
        local.privacy_operation(Args(command="replay-deletion", root=restored, output=replay,
            manifest=manifest, confirm_instance_id=deletion["instance_id"], confirm_topic_id="target",
            acknowledge_stopped_restore=True))
        recovered = base / "recovered-receipt.json"
        local.privacy_operation(Args(command="deletion-receipt", root=restored, output=recovered,
                                     topic_id="target", key=key))
        assert json.loads(replay.read_text()) == json.loads(recovered.read_text())
        with local.locked(restored), local.database(local.config(restored)), local.connect(restored) as conn:
            for table in ("vka_research.runs", "vka_research.policies", "vka_source.artifacts"):
                assert conn.execute("SELECT count(*) FROM " + table).fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM vka_privacy.topic_purges").fetchone() == (2,)
            assert conn.execute("SELECT count(*) FROM vka_vector.sources WHERE scope_id='kept'").fetchone() == (1,)
            after = conn.execute("SELECT state,reserved_microusd FROM vka_billing.operations").fetchall()
            assert after == before
        assert local.config(restored)["restore_hold"] is True
        report.update(unknown_preserved=[list(x) for x in after], original_receipt_recovered=True,
                      hold_preserved=True, unrelated_source_preserved=True, deletion_replayed=True)
        report["stages"].append(stage)
        assert not any((root / "pgdata/postmaster.pid").exists() for root in (original, restored))
        report.update(status="passed", all_owned_pg_stopped=True)
    except Exception as error:
        report.update(status="failed", failed_stage=stage, error_type=type(error).__name__)
        # Details remain in a private owned folder; never print DSNs or credentials.
        import traceback
        (base / "private-failure.txt").write_text(traceback.format_exc())
    Path(sys.argv[1]).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
