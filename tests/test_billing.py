"""Offline validation and failure boundaries. All inputs are synthetic."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from vka_core import billing
from vka_core.billing import BillingError, BillingRepository

DSN = "host=/unused dbname=billing_offline user=test"
RESPONSE, TOKEN, OPERATION = (str(uuid4()) for _ in range(3))


def policy(**changes):
    return {
        "provider": "deepseek",
        "model_id": "synthetic-model",
        "endpoint": "https://api.deepseek.com",
        "price_version": "synthetic-v1",
        "input_price_microusd_per_million": 1_000_000,
        "output_price_microusd_per_million": 2_000_000,
        "monthly_limit_microusd": 1000,
        "topic_limit_microusd": 1000,
        "call_limit_microusd": 1000,
        "input_token_limit": 1000,
        "output_token_limit": 100,
        "allowed_data": ["question", "evidence"],
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        **changes,
    }


@pytest.fixture
def repo(monkeypatch):
    monkeypatch.setattr(
        "vka_core.queue.psycopg.connect",
        Mock(side_effect=AssertionError("invalid input reached DB")),
    )
    return BillingRepository(DSN)


@pytest.mark.parametrize("dsn", [None, "", "dbname=test", "host=localhost dbname=x", "bad"])
def test_explicit_dsn(dsn):
    with pytest.raises(BillingError, match="^invalid_request$"):
        BillingRepository(dsn)


@pytest.mark.parametrize(
    "field,value",
    [
        ("provider", "other"),
        ("endpoint", "https://api.deepseek.com/"),
        ("model_id", "中"),
        ("model_id", ""),
        ("model_id", "x" * 129),
        ("price_version", "\n"),
        ("price_version", ""),
        ("monthly_limit_microusd", 0),
        ("monthly_limit_microusd", True),
        ("topic_limit_microusd", 1.5),
        ("call_limit_microusd", 10**12 + 1),
        ("input_price_microusd_per_million", -1),
        ("output_price_microusd_per_million", "1"),
        ("input_token_limit", 1_048_577),
        ("output_token_limit", 8193),
        ("allowed_data", []),
        ("allowed_data", ["question", "question"]),
        ("allowed_data", ["question", {}]),
        ("allowed_data", ["api_key"]),
        ("allowed_data", "question"),
        ("expires_at", datetime(2030, 1, 1)),
        ("expires_at", "bad"),
        ("expires_at", datetime.now(timezone.utc) - timedelta(seconds=1)),
        ("expires_at", datetime.now(timezone.utc) + timedelta(days=32)),
    ],
)
def test_policy_validation_before_db(repo, field, value):
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.put_policy("owner", "topic", policy(**{field: value}), 0, 0)


@pytest.mark.parametrize("change", ["missing", "extra"])
def test_spec_fields_exact(repo, change):
    value = policy()
    if change == "missing":
        del value["price_version"]
    else:
        value["api_key"] = "synthetic-secret"
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.put_policy("owner", "topic", value, 0, 0)


def test_policy_normalizes_without_mutating_input():
    value = policy(allowed_data=["history", "question"])
    normalized = billing._policy(value)
    assert normalized["allowed_data"] == ["history", "question"]
    assert normalized is not value and normalized["allowed_data"] is not value["allowed_data"]
    assert normalized["expires_at"].endswith("+00:00")


@pytest.mark.parametrize(
    "tokens,expected",
    [((0, 0), 0), ((1, 1), 2), ((1_000_000, 1_000_000), 2), ((1_000_000, 1_048_576), 3)],
)
def test_integer_rounding_per_component(tokens, expected):
    spec = policy(input_price_microusd_per_million=1, output_price_microusd_per_million=1)
    assert billing._cost(spec, *tokens) == expected
    assert type(billing._cost(spec, *tokens)) is int


def test_integer_rounding_large_values_has_no_float_loss():
    spec = policy(input_price_microusd_per_million=10**12, output_price_microusd_per_million=10**12)
    assert billing._cost(spec, 2**63 - 2, 2**63 - 2) == 2 * (2**63 - 2) * 10**6


@pytest.mark.parametrize(
    "changes",
    [
        {"token": "bad"},
        {"grant_version": True},
        {"context_revision": -1},
        {"payload_sha256": "f" * 63},
        {"payload_sha256": "F" * 64},
        {"data_kinds": []},
        {"data_kinds": ["secret"]},
        {"input_tokens_bound": True},
        {"input_tokens_bound": 1_048_577},
        {"output_tokens_bound": 8193},
        {"snapshot": {}},
        {"model_id": "中"},
    ],
)
def test_admit_validation_before_db(repo, changes):
    args = dict(
        owner="owner",
        topic="topic",
        response_id=RESPONSE,
        token=TOKEN,
        snapshot=None,
        context_revision=1,
        grant_version=1,
        model_id="synthetic-model",
        payload_sha256="f" * 64,
        data_kinds=["question"],
        input_tokens_bound=10,
        output_tokens_bound=5,
    )
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.admit(**(args | changes))


@pytest.mark.parametrize("value", [None, True, -1, 1.0, "1", 2**63 - 1])
def test_missing_or_invalid_usage_never_becomes_zero(repo, value):
    for it, ot in ((value, 1), (1, value)):
        for call in (
            lambda: repo.settle("owner", OPERATION, TOKEN, it, ot, "receipt"),
            lambda: repo.reconcile(
                "owner",
                OPERATION,
                "receipt",
                "settle_usage",
                it,
                ot,
                "synthetic receipt verified",
                "operator",
            ),
        ):
            with pytest.raises(BillingError, match="^invalid_request$"):
                call()


@pytest.mark.parametrize(
    "action,it,ot,reason,actor",
    [
        ("refund", None, None, "proof", "operator"),
        ("release_proven_unbilled", 0, None, "proof", "operator"),
        ("release_proven_unbilled", None, 0, "proof", "operator"),
        ("release_proven_unbilled", None, None, "", "operator"),
        ("release_proven_unbilled", None, None, "proof", ""),
        ("release_proven_unbilled", None, None, "x" * 2001, "operator"),
        ("release_proven_unbilled", None, None, "proof", "x" * 129),
    ],
)
def test_manual_reconcile_is_bounded_audited_action(repo, action, it, ot, reason, actor):
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.reconcile("owner", OPERATION, "receipt", action, it, ot, reason, actor)


@pytest.mark.parametrize("receipt", [None, "", "中", "x\n", "x" * 129])
def test_receipt_keys_before_db(repo, receipt):
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.settle("owner", OPERATION, TOKEN, 0, 0, receipt)


@pytest.mark.parametrize("version", [True, -1, 1.0, 2**63 - 1])
def test_cas_versions_before_db(repo, version):
    for call in (
        lambda: repo.put_policy("owner", "topic", policy(), version, 0),
        lambda: repo.put_policy("owner", "topic", policy(), 0, version),
        lambda: repo.revoke("owner", "topic", version),
    ):
        with pytest.raises(BillingError, match="^invalid_request$"):
            call()


@pytest.mark.parametrize(
    "version,limit",
    [
        (True, 50),
        (-1, 50),
        (1.0, 50),
        ("1", 50),
        (2**63 - 1, 50),
        (1, False),
        (1, 0),
        (1, -1),
        (1, 50.0),
        (1, "50"),
        (1, 10**12 + 1),
    ],
)
def test_account_resume_rejects_invalid_integer_bounds_before_db(repo, version, limit):
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.resume_account("owner", version, limit, f"RESUME_BILLING:owner:{version}:{limit}")


@pytest.mark.parametrize(
    "confirmation",
    [
        None,
        "RESUME_BILLING:another-owner:1:50",
        "RESUME_BILLING:owner:2:50",
        "RESUME_BILLING:owner:1:51",
        "RESUME_BILLING:owner:01:50",
        "RESUME_BILLING:owner:1:050",
        "RESUME_BILLING:owner:1:50\n",
    ],
)
def test_account_resume_requires_exact_confirmation_before_db(repo, confirmation):
    with pytest.raises(BillingError, match="^invalid_request$"):
        repo.resume_account("owner", 1, 50, confirmation)


@pytest.mark.parametrize("limit", [True, 0, 101])
def test_pagination_and_recovery_bounds(repo, limit):
    for call in (
        lambda: repo.operations("owner", "topic", limit=limit),
        lambda: repo.recover("owner", limit),
    ):
        with pytest.raises(BillingError, match="^invalid_request$"):
            call()


def test_public_allowlist_omits_all_secrets():
    now = datetime.now(timezone.utc)
    row = {
        k: None
        for k in (
            "topic_id",
            "month",
            "grant_version",
            "spec",
            "data_kinds",
            "snapshot",
            "context_revision",
            "input_tokens_bound",
            "output_tokens_bound",
            "state",
            "input_tokens",
            "output_tokens",
            "overrun",
        )
    }
    row.update(
        operation_id=uuid4(),
        response_id=uuid4(),
        reserved_microusd=Decimal(12),
        actual_microusd=Decimal(7),
        created_at=now,
        updated_at=now,
        deadline_at=now,
        dispatch_token="secret",
        token="secret",
        payload_sha256="secret",
        question="secret",
        owner_id="secret",
        api_key="secret",
    )
    public = billing._public(row)
    assert public["actual_microusd"] == 7
    assert "secret" not in json.dumps(public)
    assert not set(public) & {"dispatch_token", "token", "payload_sha256", "question", "api_key"}


@pytest.mark.parametrize(
    "state,active,gv,expired,expected",
    [
        ("dispatching", True, 1, False, False),
        ("unknown", True, 1, False, False),
        ("released", True, 1, False, False),
        ("settled", True, 1, False, True),
        ("settled", False, 1, False, False),
        ("settled", True, 2, False, False),
        ("settled", True, 1, True, False),
    ],
)
def test_guard_uses_supplied_connection(repo, monkeypatch, state, active, gv, expired, expected):
    now = datetime.now(timezone.utc)
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = dict(
        state=state,
        active=active,
        grant_version=1,
        version=gv,
        expires_at=now + timedelta(seconds=-1 if expired else 100),
    )
    monkeypatch.setattr(repo, "_now", lambda c: now)
    assert repo.guard_result(conn, "owner", "topic", RESPONSE) is expected
    assert conn.execute.call_count == 1


def test_guard_without_operation_only_allows_caller_local_refusal(repo):
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = None
    assert repo.guard_result(conn, "owner", "topic", RESPONSE)


@pytest.mark.parametrize("failure", ["connect", "execute", "commit"])
def test_driver_failures_are_static_and_cleanup(monkeypatch, failure):
    context, conn = Mock(), Mock()
    context.__enter__ = Mock(return_value=conn)
    context.__exit__ = Mock(return_value=False)
    connect = Mock(return_value=context)
    error = psycopg.OperationalError("private dsn provider body")
    if failure == "connect":
        connect.side_effect = error
    elif failure == "execute":
        conn.execute.side_effect = error
    else:
        context.__exit__.side_effect = error
    monkeypatch.setattr("vka_core.queue.psycopg.connect", connect)
    with pytest.raises(BillingError, match="^operation_failed$"):
        BillingRepository(DSN).operations("owner", "topic")
    if failure != "connect":
        context.__exit__.assert_called_once()


def test_guard_driver_failure_is_sanitized(repo):
    conn = Mock()
    conn.execute.side_effect = psycopg.OperationalError("private DSN")
    with pytest.raises(BillingError, match="^operation_failed$"):
        repo.guard_result(conn, "owner", "topic", RESPONSE)


def test_static_errors():
    assert str(BillingError("private body")) == "operation_failed"
