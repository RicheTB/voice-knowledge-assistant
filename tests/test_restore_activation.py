import copy

import pytest
from vka_core import recovery_audit
from vka_core import restore_activation as activation

NOW = "2026-11-29T03:00:00+00:00"
INSTANCE = "11111111-1111-4111-8111-111111111111"
CONFIRMATIONS = {name: True for name in activation.CONFIRMATIONS}


def snapshot(*, frozen=False, active=True, captured_at=NOW):
    tables = {
        "accounts": [{"version": 1, "monthly_limit_microusd": 1000, "frozen": frozen}],
        "months": [{"month": "2026-11", "spent": 0, "reserved": 0}],
        "grants": [
            {
                "topic_id": "topic-a",
                "version": 1,
                "active": active,
                "expires_at": NOW,
                "spent": 0,
                "reserved": 0,
                "spec_sha256": "a" * 64,
            }
        ],
        "operations": [],
        "receipts": [],
        "deletions": [],
        "topics": [{"topic_id": "topic-a", "privacy_purged": False}],
    }
    value = {
        "format": recovery_audit.FORMAT,
        "owner_id": "local",
        "instance_id": INSTANCE,
        "captured_at": captured_at,
        "tables": tables,
    }
    value["sha256"] = recovery_audit._hash(value)
    return value


def identity(root, *, device, inode, system_id):
    return {"root": root, "device": device, "inode": inode, "system_id": system_id}


SOURCE = identity("/tmp/source-root", device=1, inode=10, system_id="100")
TARGET = identity("/tmp/restored-root", device=1, inode=11, system_id="200")


def prepared_report(reference=None, restored=None, live=None):
    return activation.prepare(
        reference or snapshot(),
        restored or snapshot(captured_at="2026-11-29T03:01:00+00:00"),
        live or snapshot(captured_at="2026-11-29T03:02:00+00:00"),
        source_identity=SOURCE,
        target_identity=TARGET,
        confirmations=CONFIRMATIONS,
        prepared_at=NOW,
    )


def test_prepare_binds_equal_current_projection_and_explicit_operator_attestations():
    report = prepared_report()
    assert report["phase"] == "prepared"
    assert report["source_snapshot_sha256"] != report["target_snapshot_sha256"]
    assert report["comparison_sha256"]
    assert report["confirmations"] == CONFIRMATIONS
    assert report["provider_calls_performed"] is False
    assert report["provider_authorization_granted"] is False
    assert report["accounts_frozen_before_normal_run"] is True
    assert activation.validate(report) == report


@pytest.mark.parametrize("which", ["reference", "restored", "live"])
def test_prepare_rejects_cost_or_deletion_differences_in_any_snapshot(which):
    reference, restored, live = snapshot(), snapshot(), snapshot()
    changed = {"reference": reference, "restored": restored, "live": live}[which]
    changed["tables"]["deletions"].append(
        {
            "topic_id": "topic-a",
            "request_key": "22222222-2222-4222-8222-222222222222",
            "purged_at": NOW,
        }
    )
    changed["tables"]["topics"][0]["privacy_purged"] = True
    changed.pop("sha256")
    changed["sha256"] = recovery_audit._hash(changed)
    with pytest.raises(ValueError, match="restore_recovery_state_not_reconciled"):
        prepared_report(reference, restored, live)


def test_prepare_requires_every_operator_attestation():
    confirmations = dict(CONFIRMATIONS, costs_reviewed=False)
    with pytest.raises(ValueError, match="restore_activation_confirmation_required"):
        activation.prepare(
            snapshot(),
            snapshot(),
            snapshot(),
            source_identity=SOURCE,
            target_identity=TARGET,
            confirmations=confirmations,
            prepared_at=NOW,
        )


def test_prepare_rejects_non_boolean_attestations():
    confirmations = dict(CONFIRMATIONS, costs_reviewed=1)
    with pytest.raises(ValueError, match="restore_activation_confirmation_required"):
        activation.prepare(
            snapshot(),
            snapshot(),
            snapshot(),
            source_identity=SOURCE,
            target_identity=TARGET,
            confirmations=confirmations,
            prepared_at=NOW,
        )


def test_freeze_projection_is_idempotent_and_keeps_financial_amounts_unchanged():
    original = snapshot()
    frozen = activation.freeze_projection(original)
    assert frozen["tables"]["accounts"][0] == {
        "version": 2,
        "monthly_limit_microusd": 1000,
        "frozen": True,
    }
    assert frozen["tables"]["grants"][0]["active"] is False
    assert frozen["tables"]["grants"][0]["version"] == 2
    assert frozen["tables"]["months"] == original["tables"]["months"]
    assert activation.facts_sha256(activation.freeze_projection(frozen)) == (
        activation.facts_sha256(frozen)
    )


def test_report_digest_and_phase_transitions_are_strict():
    report = prepared_report()
    freezing = activation.transition(report, "freezing")
    assert freezing["phase"] == "freezing"
    activated = activation.transition(freezing, "activated", activated_at=NOW)
    assert activated["phase"] == "activated"
    assert activation.validate(activated) == activated
    altered = copy.deepcopy(activated)
    altered["provider_authorization_granted"] = True
    with pytest.raises(
        ValueError,
        match="restore_activation_invalid|restore_activation_digest_mismatch",
    ):
        activation.validate(altered)
    with pytest.raises(ValueError, match="restore_activation_phase_rejected"):
        activation.transition(activated, "freezing")
