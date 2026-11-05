"""Coordinator-only normal synthetic PG upgrade; run each stage with its pinned wheel."""

import argparse
import hashlib
import importlib.util
import json
import os
import traceback
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace as Args
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def facts(local, root):
    queries = {
        "raw": "SELECT encode(sha256(raw),'hex'),octet_length(raw) FROM vka_source.artifacts ORDER BY sha256",
        "messages": "SELECT topic_id,conversation_id::text,seq,role,text FROM vka_chat.messages ORDER BY topic_id,conversation_id,seq",
        "memory": "SELECT scope_key,key,version,value,deleted FROM vka_chat.memory_versions ORDER BY scope_key,key,version",
        "fees": "SELECT operation_id::text,state,reserved_microusd,actual_microusd FROM vka_billing.operations ORDER BY operation_id",
        "deletions": "SELECT topic_id,request_key::text FROM vka_privacy.topic_purges ORDER BY topic_id",
        "sealed": "SELECT scope_id,privacy_purged FROM vka_vector.scopes ORDER BY scope_id",
    }
    with local.locked(root), local.database(local.config(root)), local.connect(root) as conn:
        rows = {key: conn.execute(sql).fetchall() for key, sql in queries.items()}
    assert len(rows["raw"]) == 1
    assert len(rows["messages"]) == 3  # completed user/assistant plus unknown call's user input
    assert len(rows["memory"]) == 1
    assert len(rows["fees"]) == 1 and rows["fees"][0][1:] == ("unknown", 20, None)
    assert len(rows["deletions"]) == 1
    assert ("upgrade-deleted", True) in rows["sealed"]
    return {
        key: {"rows": len(value), "sha256": hashlib.sha256(json.dumps(value, default=str, sort_keys=True).encode()).hexdigest()}
        for key, value in rows.items()
    }


def seed(dsn):
    from vka_core.billing import BillingRepository
    from vka_core.chat_store import ChatRepository
    from vka_core.privacy import PrivacyRepository
    from vka_core.source_jobs import SourceRepository

    privacy, chat = PrivacyRepository(dsn), ChatRepository(dsn)
    privacy.create_topic("local", "upgrade-kept", "Synthetic kept topic")
    privacy.create_topic("local", "upgrade-deleted", "Synthetic deleted topic")
    chat.put_memory("local", None, "format", "SYNTHETIC_PREFERENCE", 0)
    cid = str(uuid4())
    chat.create_conversation("local", "upgrade-kept", cid, "Synthetic completed conversation")
    started = chat.begin("local", "upgrade-kept", cid, "saved-chat", "SYNTHETIC_SAVED_QUESTION", str(uuid4()))
    revision = chat.context("local", "upgrade-kept", cid)["revision"]
    answer = {"status": "insufficient_evidence", "answer": "SYNTHETIC_SAVED_ANSWER", "citations": [], "snapshot": None, "context_revision": revision, "context_limited": False, "usage": {"input_tokens": 0, "output_tokens": 0}, "model_id": None}
    assert chat.finish("local", "upgrade-kept", started["response"]["response_id"], started["token"], answer, None, revision)
    SourceRepository(dsn).submit_upload("local", "upgrade-kept", "synthetic-raw", b"SYNTHETIC_RAW_SOURCE\n", "text/plain", "raw-upload")
    billing = BillingRepository(dsn)
    billing.put_policy("local", "upgrade-kept", {
        "provider": "deepseek", "model_id": "synthetic-model", "endpoint": "https://api.deepseek.com",
        "price_version": "synthetic-v1", "input_price_microusd_per_million": 1000000,
        "output_price_microusd_per_million": 2000000, "monthly_limit_microusd": 1000,
        "topic_limit_microusd": 1000, "call_limit_microusd": 1000, "input_token_limit": 1000,
        "output_token_limit": 100, "allowed_data": ["question", "evidence"],
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }, 0, 0)
    unknown_cid = str(uuid4())
    billing.create_conversation("local", "upgrade-kept", unknown_cid, "Synthetic unknown")
    running = billing.begin("local", "upgrade-kept", unknown_cid, "unknown-fee", "SYNTHETIC_UNKNOWN_QUESTION", str(uuid4()))
    admitted = billing.admit(owner="local", topic="upgrade-kept", response_id=running["response"]["response_id"], token=running["token"], snapshot=None, context_revision=billing.context("local", "upgrade-kept", unknown_cid)["revision"], grant_version=1, model_id="synthetic-model", payload_sha256="f" * 64, data_kinds=["question"], input_tokens_bound=10, output_tokens_bound=5)
    billing.mark_unknown("local", admitted["operation"]["operation_id"], admitted["dispatch_token"])
    preview = privacy.preview("local", "upgrade-deleted")
    privacy.purge("local", "upgrade-deleted", str(uuid4()), preview["confirmation_sha256"], "upgrade-deleted", True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["baseline", "upgrade"])
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--operator", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--resume-seeded-baseline", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    assert args.base.is_absolute() and (args.base / "OWNED_SYNTHETIC_DEV029").is_file()
    spec = importlib.util.spec_from_file_location("pinned_local_operator", args.operator)
    local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(local)
    expected_version = "0.26.0" if args.stage == "baseline" else "0.27.0"
    assert version("voice-knowledge-assistant") == expected_version
    original, restored, backup = (args.base / name for name in ("original", "upgraded", "backup"))
    report = {"stage": args.stage, "package_version": expected_version, "operator_sha256": hashlib.sha256(args.operator.read_bytes()).hexdigest(), "external_calls": 0, "owned_root": str(args.base)}
    try:
        if args.stage == "baseline":
            if args.resume_seeded_baseline:
                assert not backup.exists() and not (args.base / "baseline-report.json").exists()
                assert local.config(original)["ready"] is True
                assert not (original / "pgdata/postmaster.pid").exists()
                report["resumed_after_probe_table_name_fix"] = True
            else:
                local.initialize(Args(root=original, pg_bin=Path("/opt/homebrew/opt/postgresql@17/bin"), redis_bin=Path("/opt/homebrew/bin/redis-server"), web_dist=ROOT / "apps/client/dist", model_root=ROOT / "models/bge-m3-5617a9f", assets=ROOT / "evals/bge-m3-cpu-v1/assets.json", api_port=18429))
                with local.locked(original), local.database(local.config(original)):
                    seed(local.dsn(original))
            report["facts"] = facts(local, original)
            report["backup"] = local.backup(Args(root=original, output=backup))
            local.export_recovery_state(Args(root=original, output=args.base / "reference.json"))
            report["manifest_sha256"] = hashlib.sha256((backup / "manifest.json").read_bytes()).hexdigest()
            report["original_config_sha256"] = hashlib.sha256((original / "local.json").read_bytes()).hexdigest()
            (args.base / "baseline-report.json").write_text(json.dumps(report, indent=2) + "\n")
        else:
            before = json.loads((args.base / "baseline-report.json").read_text())
            try:
                local.restore(Args(root=args.base / "must-not-exist", backup=backup))
            except local.LocalError as exc:
                assert str(exc) == "backup_version_mismatch"
            else:
                raise AssertionError("same-version restore accepted old package")
            assert not (args.base / "must-not-exist").exists()
            report["upgrade"] = local.upgrade_restore(Args(root=restored, backup=backup, acknowledge_version_change=True, expected_manifest_sha256=before["manifest_sha256"], web_dist=None))
            report["facts"] = facts(local, restored)
            assert report["facts"] == before["facts"]
            assert hashlib.sha256((backup / "manifest.json").read_bytes()).hexdigest() == before["manifest_sha256"]
            assert hashlib.sha256((original / "local.json").read_bytes()).hexdigest() == before["original_config_sha256"]
            local.export_recovery_state(Args(root=restored, output=args.base / "restored.json"))
            local.compare_recovery_state(Args(reference=args.base / "reference.json", restored=args.base / "restored.json", output=args.base / "comparison.json"))
            comparison = json.loads((args.base / "comparison.json").read_text())
            assert comparison["equal_projection"] and not comparison["safe_to_resume"]
            assert len(comparison["unresolved"]["restored"]) == 1
            assert local.config(restored)["restore_hold"] is True
            receipt = json.loads((restored / "upgrade-receipt.json").read_text())
            assert receipt["status"] == "facts_verified"
            assert receipt["policy"]["restore_hold"] is True
            report.update(facts_preserved=True, source_manifest_and_config_unchanged=True, hold_preserved=True, same_version_gate_preserved=True, comparison=comparison, upgrade_receipt=receipt)
        assert not any((path / "pgdata/postmaster.pid").exists() for path in (original, restored))
        report.update(status="passed", all_owned_pg_stopped=True)
    except Exception as exc:
        report.update(status="failed", error_type=type(exc).__name__)
        (args.base / (args.stage + "-private-failure.txt")).write_text(traceback.format_exc())
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: value for key, value in report.items() if key not in ("comparison", "upgrade_receipt")}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
