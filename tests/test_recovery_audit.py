"""Recovery compares financial facts without authorizing service or erasing unknowns."""

import copy
import json
import os
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest
from vka_core import recovery_audit as audit

NOW = "2026-11-06T03:00:00+00:00"
INSTANCE = "11111111-1111-4111-8111-111111111111"
OPERATION = "22222222-2222-4222-8222-222222222222"
RESPONSE = "33333333-3333-4333-8333-333333333333"
PURGE = "44444444-4444-4444-8444-444444444444"


def sealed(value):
    value = copy.deepcopy(value)
    value.pop("sha256", None)
    value["sha256"] = audit._hash(value)
    return value


def snapshot(state="unknown"):
    done = state in ("settled", "released")
    spent = 7 if state == "settled" else 0
    reserved = 0 if done else 50
    tables = {
        "accounts": [{"version": 1, "monthly_limit_microusd": 1000, "frozen": False}],
        "months": [{"month": "2026-11", "spent": spent, "reserved": reserved}],
        "grants": [
            {
                "topic_id": "topic-a",
                "version": 1,
                "active": False,
                "expires_at": NOW,
                "spent": spent,
                "reserved": reserved,
                "spec_sha256": "a" * 64,
            }
        ],
        "operations": [
            {
                "operation_id": OPERATION,
                "topic_id": "topic-a",
                "response_id": RESPONSE,
                "month": "2026-11",
                "grant_version": 1,
                "spec_sha256": "a" * 64,
                "input_tokens_bound": 100,
                "output_tokens_bound": 10,
                "reserved_microusd": 50,
                "state": state,
                "input_tokens": 2 if state == "settled" else None,
                "output_tokens": 1 if state == "settled" else None,
                "actual_microusd": spent if done else None,
                "overrun": False,
                "created_at": NOW,
                "updated_at": NOW,
                "deadline_at": NOW,
            }
        ],
        "receipts": [],
        "deletions": [],
        "topics": [{"topic_id": "topic-a", "privacy_purged": False}],
    }
    return sealed(
        {
            "format": audit.FORMAT,
            "owner_id": "local",
            "instance_id": INSTANCE,
            "captured_at": NOW,
            "tables": tables,
        }
    )


@pytest.mark.parametrize("state", ["unknown", "dispatching", "settled", "released"])
def test_equal_projection_never_permits_resume_and_preserves_unresolved(state):
    source = snapshot(state)
    before = copy.deepcopy(source)
    report = audit.compare(source, source)
    assert report["equal_projection"] is True
    assert report["safe_to_resume"] is False
    assert report["external_verification_required"] is True
    assert report["modifies_restore_hold"] is False
    assert report["consistency_issues"] == {"reference": [], "restored": []}
    assert bool(report["unresolved"]["reference"]) == (state in ("unknown", "dispatching"))
    assert source == before


def test_later_settlement_missing_in_restore_and_deletion_gaps_are_reported():
    reference, restored = snapshot("settled"), snapshot("unknown")
    reference["tables"]["deletions"] = [
        {"topic_id": "topic-a", "request_key": PURGE, "purged_at": NOW}
    ]
    reference["tables"]["topics"][0]["privacy_purged"] = True
    report = audit.compare(sealed(reference), restored)
    assert report["equal_projection"] is False
    assert report["differences"]["deletions"]["missing_in_restored"] == [["topic-a"]]
    changed = report["differences"]["operations"]["changed"][0]
    assert changed["reference"]["actual_microusd"] == 7
    assert changed["restored"]["actual_microusd"] is None
    assert report["unresolved"]["restored"][0]["reserved_microusd"] == 50
    assert restored["tables"]["operations"][0]["state"] == "unknown"


def test_same_topic_different_purge_receipt_is_a_conflict_not_a_match():
    ref = snapshot()
    ref["tables"]["deletions"] = [{"topic_id": "topic-a", "request_key": PURGE, "purged_at": NOW}]
    ref["tables"]["topics"][0]["privacy_purged"] = True
    target = copy.deepcopy(ref)
    target["tables"]["deletions"][0]["request_key"] = RESPONSE
    report = audit.compare(sealed(ref), sealed(target))
    assert report["differences"]["deletions"]["changed"][0]["reference"]["request_key"] == PURGE


def test_identical_but_inconsistent_ledgers_and_missing_deletion_receipts_stay_blocked():
    broken = snapshot()
    broken["tables"]["months"][0]["reserved"] = 0
    broken["tables"]["topics"][0]["privacy_purged"] = True
    report = audit.compare(sealed(broken), sealed(broken))
    assert report["equal_projection"] is True
    codes = {row["code"] for row in report["consistency_issues"]["reference"]}
    assert codes == {"ledger_totals_mismatch", "deletion_flag_receipt_mismatch"}
    assert report["safe_to_resume"] is False


@pytest.mark.parametrize("field,value", [("owner_id", "other-owner"), ("instance_id", RESPONSE)])
def test_different_origin_is_rejected(field, value):
    target = snapshot()
    target[field] = value
    with pytest.raises(ValueError, match="recovery_identity_mismatch"):
        audit.compare(snapshot(), sealed(target))


@pytest.mark.parametrize(
    "kind",
    [
        "hash",
        "duplicate",
        "extra-field",
        "bool-money",
        "negative",
        "state-tokens",
        "wrong-table",
        "naive-time",
    ],
)
def test_invalid_snapshot_cannot_be_compared_as_equal(kind):
    value = snapshot()
    if kind == "hash":
        value["sha256"] = "b" * 64
    elif kind == "duplicate":
        value["tables"]["operations"] *= 2
    elif kind == "extra-field":
        value["tables"]["operations"][0]["dispatch_token"] = "must-not-leak"
    elif kind == "bool-money":
        value["tables"]["months"][0]["reserved"] = True
    elif kind == "negative":
        value["tables"]["months"][0]["spent"] = -1
    elif kind == "state-tokens":
        value["tables"]["operations"][0]["input_tokens"] = 1
    elif kind == "wrong-table":
        value["tables"]["prompts"] = []
    else:
        value["captured_at"] = "2026-11-06T03:00:00"
    if kind != "hash":
        value = sealed(value)
    with pytest.raises(ValueError):
        audit.compare(value, value)


def test_row_order_and_capture_time_are_not_changes_to_business_facts():
    left = snapshot()
    left["tables"]["topics"].append({"topic_id": "topic-b", "privacy_purged": False})
    right = copy.deepcopy(left)
    right["tables"]["topics"].reverse()
    right["captured_at"] = "2026-11-06T04:00:00+00:00"
    assert audit.compare(sealed(left), sealed(right))["equal_projection"] is True


@pytest.mark.parametrize("kind", ["response_id", "deletion_key"])
def test_duplicate_secondary_database_identities_are_rejected(kind):
    value = snapshot()
    if kind == "response_id":
        second = dict(value["tables"]["operations"][0], operation_id=PURGE)
        value["tables"]["operations"].append(second)
        value["tables"]["months"][0]["reserved"] = 100
        value["tables"]["grants"][0]["reserved"] = 100
    else:
        value["tables"]["deletions"] = [
            {"topic_id": topic, "request_key": PURGE, "purged_at": NOW}
            for topic in ("topic-a", "topic-b")
        ]
        value["tables"]["topics"] = [
            {"topic_id": topic, "privacy_purged": True} for topic in ("topic-a", "topic-b")
        ]
    with pytest.raises(ValueError):
        audit.compare(sealed(value), sealed(value))


@pytest.mark.parametrize(
    "kind,expected",
    [("grant", "grant_topic_missing"), ("released", "released_operation_has_charge")],
)
def test_balanced_totals_do_not_hide_missing_scope_or_charged_release(kind, expected):
    value = snapshot("released")
    if kind == "grant":
        value["tables"]["topics"] = []
    else:
        value["tables"]["operations"][0]["actual_microusd"] = 7
        value["tables"]["months"][0]["spent"] = 7
        value["tables"]["grants"][0]["spent"] = 7
    result = audit.compare(sealed(value), sealed(value))
    assert result["equal_projection"] is True
    assert expected in {issue["code"] for issue in result["consistency_issues"]["reference"]}
    assert result["safe_to_resume"] is False


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class Connection:
    def __init__(self, isolation="repeatable read", read_only="on"):
        self.isolation, self.read_only, self.queries = isolation, read_only, []

    def execute(self, query, parameters=None):
        self.queries.append((query, parameters))
        assert query.startswith("SELECT ")
        if "current_setting" in query:
            return Cursor([(self.isolation, self.read_only)])
        if "FROM vka_privacy.instance" in query:
            return Cursor([(UUID(INSTANCE),)])
        if "transaction_timestamp" in query:
            return Cursor([(datetime.fromisoformat(NOW),)])
        assert parameters == ("local", audit.MAX_ROWS + 1)
        for name, sql_table in audit.SQL_TABLES.items():
            if f" FROM {sql_table} " in query:
                return Cursor(
                    [
                        tuple(
                            Decimal(value) if field in ("spent", "reserved") else value
                            for field, value in row.items()
                        )
                        for row in snapshot()["tables"][name]
                    ]
                )
        pytest.fail(query)


def test_capture_is_parameterized_bounded_read_only_projection_with_digest_only_fields():
    conn = Connection()
    value = audit.capture(conn)
    assert value["tables"] == snapshot()["tables"]
    sql = "\n".join(query for query, _ in conn.queries)
    assert "SELECT *" not in sql and "dispatch_token" not in sql and "payload_sha256" not in sql
    assert "sha256(convert_to(spec::text" in sql and "sha256(convert_to(event::text" in sql
    assert all(parameters is None or parameters[0] == "local" for _, parameters in conn.queries)


@pytest.mark.parametrize(
    "isolation,read_only", [("read committed", "on"), ("repeatable read", "off")]
)
def test_capture_refuses_unstable_or_writable_connection(isolation, read_only):
    conn = Connection(isolation, read_only)
    with pytest.raises(ValueError, match="stable_read_only"):
        audit.capture(conn)
    assert len(conn.queries) == 1


def test_capture_write_mode_is_explicit_and_still_uses_repeatable_read():
    conn = Connection(read_only="off")
    value = audit.capture(conn, require_read_only=False)
    assert value["tables"] == snapshot()["tables"]
    assert conn.queries[0][0].startswith("SELECT current_setting")


def test_capture_does_not_truncate_when_count_limit_is_reached(monkeypatch):
    monkeypatch.setattr(audit, "MAX_ROWS", 1)
    with pytest.raises(ValueError, match="row_limit"):
        audit.capture(Connection())


def test_private_new_file_roundtrip_and_existing_output_is_preserved(tmp_path):
    path = tmp_path.resolve() / "state.json"
    value = snapshot()
    with audit.output_file(path) as write:
        write(value)
    assert path.stat().st_mode & 0o777 == 0o600
    assert audit.read_snapshot(path) == value
    original = path.read_bytes()
    with pytest.raises(ValueError, match="new output"):
        with audit.output_file(path):
            pytest.fail("existing destination accepted")
    assert path.read_bytes() == original


def test_duplicate_json_keys_and_links_and_fifo_refused(tmp_path):
    path = tmp_path.resolve() / "state.json"
    path.write_text('{"format":"a","format":"b"}')
    with pytest.raises(ValueError, match="duplicate"):
        audit.read_snapshot(path)
    path.write_text(json.dumps(snapshot()))
    alias = path.with_name("alias.json")
    alias.symlink_to(path)
    hard = path.with_name("hard.json")
    os.link(path, hard)
    fifo = path.with_name("fifo")
    os.mkfifo(fifo)
    for entry in (alias, path, hard, fifo):
        with pytest.raises((ValueError, OSError)):
            audit.read_snapshot(entry)


def test_output_parent_fd_stays_pinned_across_directory_replacement(tmp_path):
    parent = tmp_path.resolve() / "destination"
    parent.mkdir()
    elsewhere = tmp_path.resolve() / "elsewhere"
    elsewhere.mkdir()
    moved = tmp_path.resolve() / "moved"
    with audit.output_file(parent / "report.json") as write:
        parent.rename(moved)
        parent.symlink_to(elsewhere, target_is_directory=True)
        write(snapshot())
    assert (moved / "report.json").exists()
    assert not (elsewhere / "report.json").exists()


def test_file_size_and_rendered_output_limits_refuse_without_partial_file(tmp_path, monkeypatch):
    path = tmp_path.resolve() / "large.json"
    monkeypatch.setattr(audit, "MAX_BYTES", 20)
    path.write_text(" " * 21)
    with pytest.raises(ValueError):
        audit.read_snapshot(path)
    target = path.with_name("output.json")
    with audit.output_file(target) as write:
        with pytest.raises(ValueError, match="output_byte_limit"):
            write(snapshot())
    assert not target.exists()
