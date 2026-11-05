"""Normal owned PG recovery audit with synthetic fees, no signal or network probes."""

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
spec = importlib.util.spec_from_file_location("dev027_local", ROOT / "scripts/local_mvp.py")
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


def seed(dsn):
    from vka_core.billing import BillingRepository
    from vka_core.privacy import PrivacyRepository

    privacy, billing = PrivacyRepository(dsn), BillingRepository(dsn)
    operations = {}
    for index, topic in enumerate(("target", "kept")):
        privacy.create_topic("local", topic, "SYNTHETIC_PRIVATE_TITLE")
        billing.put_policy("local", topic, {
            "provider": "deepseek", "model_id": "synthetic-model", "endpoint": "https://api.deepseek.com",
            "price_version": "synthetic-v1", "input_price_microusd_per_million": 1000000,
            "output_price_microusd_per_million": 2000000, "monthly_limit_microusd": 1000,
            "topic_limit_microusd": 1000, "call_limit_microusd": 1000, "input_token_limit": 1000,
            "output_token_limit": 100, "allowed_data": ["question", "evidence"],
            "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        }, index, 0)
        cid = str(uuid4())
        billing.create_conversation("local", topic, cid, "SYNTHETIC_PRIVATE_CHAT")
        started = billing.begin("local", topic, cid, "synthetic-seed", "SYNTHETIC_PRIVATE_QUESTION", str(uuid4()))
        admitted = billing.admit(owner="local", topic=topic, response_id=started["response"]["response_id"],
            token=started["token"], snapshot=None, context_revision=billing.context("local", topic, cid)["revision"],
            grant_version=1, model_id="synthetic-model", payload_sha256="f" * 64,
            data_kinds=["question"], input_tokens_bound=10, output_tokens_bound=5)
        billing.mark_unknown("local", admitted["operation"]["operation_id"], admitted["dispatch_token"])
        operations[topic] = admitted
    return operations


def main():
    os.umask(0o077)
    base = Path(tempfile.mkdtemp(prefix="vka-dev027-", dir="/private/tmp"))
    (base / "OWNED_SYNTHETIC_DEV027").write_text("normal recovery audit only\n")
    original, restored, backup = (base / name for name in ("original", "restored", "backup"))
    report = {"owned_root": str(base), "provider_calls": 0, "source_calls": 0, "stages": []}
    stage = "initialize"
    try:
        local.initialize(Args(root=original, pg_bin=Path("/opt/homebrew/opt/postgresql@17/bin"),
            redis_bin=Path("/opt/homebrew/bin/redis-server"),
            web_dist=ROOT / "evals/upload-readiness-v1/frontend-build-fix1",
            model_root=ROOT / "models/bge-m3-5617a9f", assets=ROOT / "evals/bge-m3-cpu-v1/assets.json", api_port=18427))
        report["stages"].append(stage)
        stage = "seed_two_unknowns"
        with local.locked(original), local.database(local.config(original)):
            operations = seed(local.dsn(original))
        report["stages"].append(stage)
        stage = "backup_original"
        report["backup"] = local.backup(Args(root=original, output=backup))
        report["stages"].append(stage)
        stage = "later_settlement_and_purge"
        from vka_core.billing import BillingRepository
        from vka_core.privacy import PrivacyRepository
        with local.locked(original), local.database(local.config(original)):
            billing, privacy = BillingRepository(local.dsn(original)), PrivacyRepository(local.dsn(original))
            operation = operations["target"]
            billing.settle("local", operation["operation"]["operation_id"], operation["dispatch_token"], 2, 1, "SYNTHETIC_PRIVATE_RECEIPT")
            preview = privacy.preview("local", "target")
            privacy.purge("local", "target", str(uuid4()), preview["confirmation_sha256"], "target", True)
        reference = base / "reference.json"
        local.export_recovery_state(Args(root=original, output=reference))
        report["stages"].append(stage)
        stage = "restore_new_hold_root"
        local.restore(Args(root=restored, backup=backup))
        before = base / "restored-before.json"
        local.export_recovery_state(Args(root=restored, output=before))
        diff = base / "comparison-before.json"
        local.compare_recovery_state(Args(reference=reference, restored=before, output=diff))
        comparison = json.loads(diff.read_text())
        assert comparison["safe_to_resume"] is False
        assert comparison["equal_projection"] is False
        assert comparison["differences"]["deletions"]["missing_in_restored"] == [["target"]]
        assert len(comparison["differences"]["operations"]["changed"]) == 1
        assert len(comparison["unresolved"]["restored"]) == 2
        assert comparison["consistency_issues"] == {"reference": [], "restored": []}
        report["comparison_before"] = comparison
        report["stages"].append(stage)
        stage = "replay_deletion_only_does_not_fix_finances"
        manifest = base / "deletion.json"
        local.privacy_operation(Args(command="export-deletion", root=original, output=manifest, topic_id="target"))
        deletion = json.loads(manifest.read_text())
        local.privacy_operation(Args(command="replay-deletion", root=restored, output=base / "replayed.json",
            manifest=manifest, confirm_instance_id=deletion["instance_id"], confirm_topic_id="target", acknowledge_stopped_restore=True))
        after = base / "restored-after.json"
        local.export_recovery_state(Args(root=restored, output=after))
        diff_after = base / "comparison-after.json"
        local.compare_recovery_state(Args(reference=reference, restored=after, output=diff_after))
        comparison = json.loads(diff_after.read_text())
        assert comparison["differences"]["deletions"] == {"missing_in_restored": [], "extra_in_restored": [], "changed": []}
        assert comparison["equal_projection"] is False and comparison["safe_to_resume"] is False
        assert len(comparison["unresolved"]["restored"]) == 2
        assert comparison["consistency_issues"] == {"reference": [], "restored": []}
        assert local.config(restored)["restore_hold"] is True
        report["comparison_after_deletion_replay"] = comparison
        for path in (reference, before, after):
            raw = path.read_text()
            assert "SYNTHETIC_PRIVATE" not in raw and "dispatch_token" not in raw and "api.deepseek.com" not in raw
            assert "synthetic-model" not in raw and '"spec"' not in raw and '"event"' not in raw
            assert path.stat().st_mode & 0o777 == 0o600
        report.update(private_prose_absent=True, hold_preserved=True, unknowns_not_refunded=True)
        report["stages"].append(stage)
        assert not any((root / "pgdata/postmaster.pid").exists() for root in (original, restored))
        report.update(status="passed", all_owned_pg_stopped=True)
    except Exception as error:
        report.update(status="failed", failed_stage=stage, error_type=type(error).__name__)
        import traceback
        (base / "private-failure.txt").write_text(traceback.format_exc())
    Path(sys.argv[1]).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in report.items() if not k.startswith("comparison")}, ensure_ascii=False))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
