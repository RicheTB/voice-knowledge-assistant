"""Synthetic billing tests on pg_dsn's validated, disposable PG17 database.

Run scripts/test_pg_queue.py with existing PG17/pgvector binaries. No supplier
requests, production database, model or credentials are used. Without the owned
cluster fixture these tests are NOT executed; a skip is not billing validation.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from threading import Barrier, Event, local
from uuid import uuid4

import psycopg
import pytest
from vka_core import billing_cli
from vka_core.billing import BillingError, BillingRepository
from vka_core.chat_store import ChatRepository
from vka_core.index_lifecycle import IndexRepository


def spec(**changes):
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
def state(pg_dsn):
    IndexRepository(pg_dsn).migrate()
    ChatRepository(pg_dsn).migrate()
    repo = BillingRepository(pg_dsn)
    repo.migrate()
    with psycopg.connect(pg_dsn) as conn:
        for owner, topic in (("owner", "topic"), ("owner", "other"), ("other", "topic")):
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES (%s,%s)", (owner, topic)
            )
    return repo


def configure(repo, topic="topic", **changes):
    current = repo.summary("owner", topic)
    return repo.put_policy(
        "owner",
        topic,
        spec(**changes),
        current["owner_version"],
        current["grant"]["version"] if current["grant"] else 0,
    )


def begin(repo, topic="topic"):
    conversation = str(uuid4())
    repo.create_conversation("owner", topic, conversation, "合成会话")
    return repo.begin("owner", topic, conversation, "synthetic-key", "合成问题", str(uuid4()))


def admit(repo, started=None, topic="topic", **changes):
    started = started or begin(repo, topic)
    args = dict(
        owner="owner",
        topic=topic,
        response_id=started["response"]["response_id"],
        token=started["token"],
        snapshot=None,
        context_revision=repo.context("owner", topic, started["response"]["conversation_id"])[
            "revision"
        ],
        grant_version=repo.summary("owner", topic)["grant"]["version"],
        model_id="synthetic-model",
        payload_sha256="f" * 64,
        data_kinds=["question"],
        input_tokens_bound=10,
        output_tokens_bound=5,
    )
    return repo.admit(**(args | changes))


def settle(repo, admitted, it=4, ot=2, key="settlement"):
    return repo.settle(
        "owner", admitted["operation"]["operation_id"], admitted["dispatch_token"], it, ot, key
    )


def unknown(repo, admitted):
    return repo.mark_unknown(
        "owner", admitted["operation"]["operation_id"], admitted["dispatch_token"]
    )


def guard(repo, response_id, topic="topic"):
    with repo._transaction() as conn:
        repo._owner(conn, "owner")
        repo._scope(conn, "owner", topic)
        return repo.guard_result(conn, "owner", topic, response_id)


def totals(repo, topic="topic"):
    value = repo.summary("owner", topic)
    return value["spent"], value["reserved"], value["topic_spent"], value["topic_reserved"]


def test_explicit_migration_and_unconfigured_summary(state):
    state.migrate()
    value = state.summary("owner", "topic")
    assert value["owner_version"] == 0 and value["grant"] is None
    assert value["monthly_limit_microusd"] is None and not value["frozen"]
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.accounts").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM vka_billing.migrations").fetchone()[0] == 1


def test_policy_cas_replay_and_owner_revision(state):
    value = spec()
    first = state.put_policy("owner", "topic", value, 0, 0)
    assert first["owner_version"] == first["grant"]["version"] == 1
    assert set(first["grant"]) == {"version", "active", "spec"}
    assert state.put_policy("owner", "topic", value, 0, 0) == first
    with pytest.raises(BillingError, match="^version_conflict$"):
        state.put_policy("owner", "topic", value | {"model_id": "changed"}, 0, 0)
    configure(state, "other")
    with pytest.raises(BillingError, match="^version_conflict$"):
        state.put_policy("owner", "topic", value, 0, 0)
    with psycopg.connect(state._dsn) as conn:
        assert (
            conn.execute(
                "SELECT revision FROM vka_chat.owner_context WHERE owner_id='owner'"
            ).fetchone()[0]
            == 2
        )


def test_revoke_replay_keeps_reservation_and_bumps_revision_once(state):
    configure(state)
    admitted = admit(state)
    first = state.revoke("owner", "topic", 1)
    assert first["grant"]["version"] == 2 and not first["grant"]["active"]
    assert state.revoke("owner", "topic", 1) == first
    assert totals(state) == (0, 20, 0, 20)
    with pytest.raises(BillingError, match="^version_conflict$"):
        state.revoke("owner", "topic", 2)
    assert settle(state, admitted)["actual_microusd"] == 8
    assert not guard(state, admitted["operation"]["response_id"])
    with psycopg.connect(state._dsn) as conn:
        assert (
            conn.execute(
                "SELECT revision FROM vka_chat.owner_context WHERE owner_id='owner'"
            ).fetchone()[0]
            == 2
        )


def test_atomic_three_layers_and_response_single_dispatch(state):
    configure(state)
    started = begin(state)
    admitted = admit(state, started)
    assert admitted["operation"]["reserved_microusd"] == 20
    assert totals(state) == (0, 20, 0, 20)
    replay = admit(state, started, payload_sha256="a" * 64, token=str(uuid4()))
    assert replay == {"created": False, "operation": admitted["operation"]}
    assert "dispatch_token" not in replay
    assert totals(state) == (0, 20, 0, 20)
    assert not guard(state, started["response"]["response_id"])
    assert settle(state, admitted)["actual_microusd"] == 8
    assert totals(state) == (8, 0, 8, 0)
    assert guard(state, started["response"]["response_id"])


@pytest.mark.parametrize(
    "field", ["monthly_limit_microusd", "topic_limit_microusd", "call_limit_microusd"]
)
def test_each_budget_layer_rejects_without_any_persistent_reservation(state, field):
    configure(state, **{field: 19})
    started = begin(state)
    with pytest.raises(BillingError, match="^budget_exceeded$"):
        admit(state, started)
    assert totals(state) == (0, 0, 0, 0)
    assert (
        state.operation_for_response("owner", "topic", started["response"]["response_id"]) is None
    )
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.months").fetchone()[0] == 0


def test_concurrent_topics_share_month_budget(state):
    configure(state, monthly_limit_microusd=20)
    configure(state, "other", monthly_limit_microusd=20)
    starts = [(topic, begin(state, topic)) for topic in ("topic", "other")]
    barrier = Barrier(2)

    def attempt(item):
        topic, started = item
        barrier.wait(timeout=3)
        try:
            return admit(state, started, topic)["created"]
        except BillingError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, starts))
    assert outcomes.count(True) == 1 and outcomes.count("budget_exceeded") == 1
    assert state.summary("owner", "topic")["reserved"] == 20
    assert sum(state.summary("owner", t)["topic_reserved"] for t in ("topic", "other")) == 20


def test_concurrent_same_topic_and_response_only_one_creator(state):
    configure(state, topic_limit_microusd=20)
    started = begin(state)
    barrier = Barrier(4)

    def attempt(_):
        barrier.wait(timeout=3)
        return admit(state, started)

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(attempt, range(4)))
    assert sum(r["created"] for r in outcomes) == 1
    assert sum("dispatch_token" in r for r in outcomes) == 1
    assert len({r["operation"]["operation_id"] for r in outcomes}) == 1
    assert totals(state) == (0, 20, 0, 20)


def test_concurrent_different_responses_share_lifetime_topic_budget(state):
    configure(state, topic_limit_microusd=20)
    starts = [begin(state), begin(state)]
    barrier = Barrier(2)

    def attempt(started):
        barrier.wait(timeout=3)
        try:
            return admit(state, started)["created"]
        except BillingError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, starts))
    assert outcomes.count(True) == 1 and outcomes.count("budget_exceeded") == 1
    assert totals(state) == (0, 20, 0, 20)


@pytest.mark.parametrize(
    "change,code",
    [
        ("cancel", "response_ineligible"),
        ("expired", "response_ineligible"),
        ("token", "response_ineligible"),
        ("deleted", "not_found"),
        ("forget", "context_changed"),
        ("source", "snapshot_changed"),
        ("revision", "context_changed"),
        ("grant", "authorization_denied"),
        ("model", "authorization_denied"),
        ("data", "authorization_denied"),
        ("input", "authorization_denied"),
        ("output", "authorization_denied"),
        ("expired_grant", "authorization_denied"),
        ("revoke", "authorization_denied"),
    ],
)
def test_invalid_admission_never_creates_operation_or_occupation(state, change, code):
    configure(state)
    started = begin(state)
    response_id = started["response"]["response_id"]
    args = {}
    if change == "cancel":
        state.cancel("owner", "topic", response_id)
    elif change == "expired":
        with psycopg.connect(state._dsn) as conn:
            conn.execute(
                "UPDATE vka_chat.responses SET deadline_at=clock_timestamp() "
                "- interval '1 second' WHERE response_id=%s",
                (response_id,),
            )
    elif change == "token":
        args["token"] = str(uuid4())
    elif change == "deleted":
        state.delete_conversation("owner", "topic", started["response"]["conversation_id"])
        # The helper reads context; call admit directly below for this case.
    elif change == "forget":
        state.put_memory("owner", None, "synthetic", "synthetic memory", 0)
        state.delete_memory("owner", None, "synthetic", 1)
    elif change == "source":
        args["snapshot"] = dict(generation_id=str(uuid4()), index_revision=0, data_revision=0)
        with psycopg.connect(state._dsn) as conn:
            conn.execute(
                "UPDATE vka_vector.scopes SET data_revision=1 "
                "WHERE owner_id='owner' AND scope_id='topic'"
            )
    elif change == "revision":
        args["context_revision"] = 0
    elif change == "grant":
        args["grant_version"] = 2
    elif change == "model":
        args["model_id"] = "different-model"
    elif change == "data":
        args["data_kinds"] = ["profile_memory"]
    elif change == "input":
        args["input_tokens_bound"] = 1001
    elif change == "output":
        args["output_tokens_bound"] = 101
    elif change == "expired_grant":
        with psycopg.connect(state._dsn) as conn:
            conn.execute(
                "UPDATE vka_billing.grants SET expires_at=clock_timestamp() - interval '1 second'"
            )
    elif change == "revoke":
        state.revoke("owner", "topic", 1)
        # Use current revision so this test exercises grant authorization.
        with psycopg.connect(state._dsn) as conn:
            conn.execute(
                "UPDATE vka_chat.responses SET context_revision=2 WHERE response_id=%s",
                (response_id,),
            )
    with pytest.raises(BillingError, match=f"^{code}$"):
        if change == "deleted":
            state.admit(
                "owner",
                "topic",
                response_id,
                started["token"],
                None,
                1,
                1,
                "synthetic-model",
                "f" * 64,
                ["question"],
                10,
                5,
            )
        else:
            admit(state, started, **args)
    assert totals(state) == (0, 0, 0, 0)
    assert state.operation_for_response("owner", "topic", response_id) is None


def test_admission_waits_for_same_owner_cancel_lock(state, monkeypatch):
    configure(state)
    started = begin(state)
    response_id = started["response"]["response_id"]
    reached_owner = Event()
    original = state._owner

    def observed(conn, owner):
        reached_owner.set()
        return original(conn, owner)

    monkeypatch.setattr(state, "_owner", observed)
    # The concurrent call uses explicit inputs so the event is the admit lock.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with state._transaction() as conn:
            original(conn, "owner")
            pending = pool.submit(
                state.admit,
                "owner",
                "topic",
                response_id,
                started["token"],
                None,
                1,
                1,
                "synthetic-model",
                "f" * 64,
                ["question"],
                10,
                5,
            )
            assert reached_owner.wait(1) and not pending.done()
            state._terminal(conn, response_id, "cancelled", "cancelled")
        with pytest.raises(BillingError, match="^response_ineligible$"):
            pending.result(timeout=3)
    assert totals(state) == (0, 0, 0, 0)


@pytest.mark.parametrize("terminal", ["cancel", "delete", "forget"])
def test_late_settlement_is_independent_of_chat_terminal_or_memory(state, terminal):
    configure(state)
    started = begin(state)
    admitted = admit(state, started)
    if terminal == "cancel":
        state.cancel("owner", "topic", started["response"]["response_id"])
    elif terminal == "delete":
        state.delete_conversation("owner", "topic", started["response"]["conversation_id"])
    else:
        state.put_memory("owner", None, "synthetic", "forgotten", 0)
        state.delete_memory("owner", None, "synthetic", 1)
    assert settle(state, admitted)["state"] == "settled"
    assert totals(state) == (8, 0, 8, 0)


def test_limit_and_price_update_does_not_reset_totals_or_frozen_price(state):
    configure(state)
    admitted = admit(state)
    configure(
        state,
        monthly_limit_microusd=1,
        topic_limit_microusd=1,
        input_price_microusd_per_million=10**12,
    )
    assert totals(state) == (0, 20, 0, 20)
    assert settle(state, admitted)["actual_microusd"] == 8
    assert totals(state) == (8, 0, 8, 0)
    assert not guard(state, admitted["operation"]["response_id"])
    with pytest.raises(BillingError, match="^budget_exceeded$"):
        admit(state)


def test_repeated_concurrent_settlement_and_receipt_conflicts(state):
    configure(state)
    admitted = admit(state)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: settle(state, admitted), range(4)))
    assert all(r == results[0] for r in results)
    assert totals(state) == (8, 0, 8, 0)
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        settle(state, admitted, it=5)
    with pytest.raises(BillingError, match="^operation_conflict$"):
        settle(state, admitted, key="different")
    second = admit(state)
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        settle(state, second)
    assert totals(state) == (8, 20, 8, 20)


def test_invalid_or_wrong_token_settlement_preserves_reservation(state):
    configure(state)
    admitted = admit(state)
    for it, token, code in (
        (None, admitted["dispatch_token"], "invalid_request"),
        (1, str(uuid4()), "authorization_denied"),
    ):
        with pytest.raises(BillingError, match=f"^{code}$"):
            state.settle("owner", admitted["operation"]["operation_id"], token, it, 1, "key")
    assert totals(state) == (0, 20, 0, 20)


@pytest.mark.parametrize("it,ot,actual", [(11, 0, 11), (0, 6, 12), (10000, 5000, 20000)])
def test_usage_overrun_records_cost_and_freezes_owner_across_topics(state, it, ot, actual):
    configure(state)
    configure(state, "other")
    admitted = admit(state)
    result = settle(state, admitted, it, ot)
    assert result["overrun"] and result["actual_microusd"] == actual
    assert totals(state) == (actual, 0, actual, 0)
    assert state.summary("owner", "other")["frozen"]
    configure(state, "other", monthly_limit_microusd=10**12)
    with pytest.raises(BillingError, match="^account_frozen$"):
        admit(state, topic="other")


def resume_account(repo, version, limit=1000, owner="owner"):
    return repo.resume_account(owner, version, limit, f"RESUME_BILLING:{owner}:{version}:{limit}")


def freeze_account(repo):
    # Simulate a frozen account independently of the case being checked.
    with psycopg.connect(repo._dsn) as conn:
        conn.execute("UPDATE vka_billing.accounts SET frozen=true WHERE owner_id='owner'")


def resume_snapshot(repo):
    with psycopg.connect(repo._dsn) as conn:
        return {
            "accounts": conn.execute(
                "SELECT * FROM vka_billing.accounts ORDER BY owner_id"
            ).fetchall(),
            "context": conn.execute(
                "SELECT * FROM vka_chat.owner_context ORDER BY owner_id"
            ).fetchall(),
            "grants": conn.execute(
                "SELECT * FROM vka_billing.grants ORDER BY owner_id,topic_id"
            ).fetchall(),
            "months": conn.execute(
                "SELECT * FROM vka_billing.months ORDER BY owner_id,month"
            ).fetchall(),
            "operations": conn.execute(
                "SELECT * FROM vka_billing.operations ORDER BY operation_id"
            ).fetchall(),
            "receipts": conn.execute(
                "SELECT * FROM vka_billing.receipts ORDER BY owner_id,receipt_key"
            ).fetchall(),
        }


def resume_cli_args(tmp_path, version, limit):
    request, receipt = tmp_path / "resume.json", tmp_path / "receipt.json"
    request.write_text(
        json.dumps(
            {
                "expected_owner_version": version,
                "monthly_limit_microusd": limit,
                "confirmation": f"RESUME_BILLING:owner:{version}:{limit}",
            }
        )
    )
    argv = ["account-resume", "--owner-id", "owner", "--input", str(request)]
    return [*argv, "--output", str(receipt)], receipt


def test_account_resume_cli_preserves_grants_and_ledger_and_bumps_versions_once(
    state, tmp_path, monkeypatch
):
    configure(state)
    configure(state, "other")
    state.put_policy("other", "topic", spec(), 0, 0)
    assert settle(state, admit(state), it=11, ot=0)["overrun"]
    state.revoke("owner", "topic", 1)
    prior = state.revoke("owner", "other", 1)
    version = prior["owner_version"]
    assert prior["frozen"]
    before = resume_snapshot(state)

    argv, receipt = resume_cli_args(tmp_path, version, 250)
    monkeypatch.setenv("VKA_DATABASE_URL", state._dsn)
    assert billing_cli.main(argv) == 0
    assert json.loads(receipt.read_text()) == {
        "owner_id": "owner",
        "previous_owner_version": version,
        "owner_version": version + 1,
        "monthly_limit_microusd": 250,
        "resumed": True,
    }
    after = resume_snapshot(state)
    assert after.pop("accounts") == [
        ("other", 1, 1000, False),
        ("owner", version + 1, 250, False),
    ]
    assert before.pop("accounts")[-1] == ("owner", version, 1000, True)
    prior_context = before.pop("context")
    assert after.pop("context") == [prior_context[0], ("owner", prior_context[1][1] + 1)]
    assert after == before


@pytest.mark.parametrize("limit", [1, 10**12])
def test_account_resume_concurrent_cas_commits_once(state, limit):
    configure(state)
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    before_context = resume_snapshot(state)["context"]
    barrier = Barrier(2)

    def attempt(_):
        barrier.wait(timeout=5)
        try:
            return resume_account(state, version, limit)
        except BillingError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, range(2)))
    assert results.count("version_conflict") == 1
    receipt = next(value for value in results if isinstance(value, dict))
    assert receipt["owner_version"] == version + 1 and receipt["monthly_limit_microusd"] == limit
    after = resume_snapshot(state)
    assert after["accounts"] == [("owner", version + 1, limit, False)]
    assert after["context"] == [("owner", before_context[0][1] + 1)]
    with pytest.raises(BillingError, match="^version_conflict$"):
        resume_account(state, version, limit)
    with pytest.raises(BillingError, match="^authorization_denied$"):
        resume_account(state, version + 1, limit)
    assert resume_snapshot(state) == after


def test_account_resume_rejects_missing_account_without_creating_owner_context(state):
    before = resume_snapshot(state)
    with pytest.raises(BillingError, match="^not_found$"):
        resume_account(state, 0, owner="no-account")
    assert resume_snapshot(state) == before


def test_account_resume_rejects_active_grant_in_another_topic(state):
    configure(state)
    configure(state, "other")
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    before = resume_snapshot(state)
    with pytest.raises(BillingError, match="^authorization_denied$"):
        resume_account(state, version)
    assert resume_snapshot(state) == before


@pytest.mark.parametrize("operation_state", ["unknown", "dispatching"])
def test_account_resume_rejects_pending_operation_even_with_zero_balances(state, operation_state):
    configure(state)
    admitted = admit(state)
    if operation_state == "unknown":
        assert unknown(state, admitted)["state"] == "unknown"
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    # Isolate the operation gate from the independent reservation gate.
    with psycopg.connect(state._dsn) as conn:
        conn.execute("UPDATE vka_billing.grants SET reserved=0 WHERE owner_id='owner'")
        conn.execute("UPDATE vka_billing.months SET reserved=0 WHERE owner_id='owner'")
    before = resume_snapshot(state)
    with pytest.raises(BillingError, match="^operation_conflict$"):
        resume_account(state, version)
    assert resume_snapshot(state) == before


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE vka_billing.grants SET reserved=1 WHERE owner_id='owner' AND topic_id='topic'",
        "INSERT INTO vka_billing.months(owner_id,month,reserved) VALUES ('owner','2000-01',1)",
    ],
    ids=["inactive-grant", "historical-month"],
)
def test_account_resume_rejects_any_reserved_balance(state, statement):
    configure(state)
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(statement)
    before = resume_snapshot(state)
    with pytest.raises(BillingError, match="^operation_conflict$"):
        resume_account(state, version)
    assert resume_snapshot(state) == before


def test_account_resume_limits_current_utc_month_spent(state, monkeypatch):
    configure(state)
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    # The supplied timestamp is March locally, but the billing month is February UTC.
    local_time = datetime.fromisoformat("2026-03-01T00:01+01:00")
    monkeypatch.setattr(state, "_now", lambda conn: local_time)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "INSERT INTO vka_billing.months(owner_id,month,spent) "
            "VALUES ('owner','2026-02',50),('owner','2026-01',10000)"
        )
    before = resume_snapshot(state)
    with pytest.raises(BillingError, match="^budget_exceeded$"):
        resume_account(state, version, limit=49)
    assert resume_snapshot(state) == before
    assert resume_account(state, version, limit=50)["monthly_limit_microusd"] == 50


@pytest.mark.parametrize(
    "stage,exit_code,commits,message",
    [
        ("stale_version", 2, 0, "no change was committed"),
        ("precommit_error", 2, 0, "no change was committed"),
        ("commit_rejected", 2, 1, "no change was committed"),
        ("ack_lost", 4, 1, "commit may be unknown"),
        ("after_commit", 3, 1, "committed; receipt unavailable"),
        ("after_repository_return", 3, 1, "committed; receipt unavailable"),
        ("receipt_error", 3, 1, "committed; receipt unavailable"),
    ],
)
def test_account_resume_cli_distinguishes_commit_outcomes(
    state, tmp_path, monkeypatch, capsys, stage, exit_code, commits, message
):
    configure(state)
    version = state.revoke("owner", "topic", 1)["owner_version"]
    freeze_account(state)
    if stage == "commit_rejected":
        with psycopg.connect(state._dsn) as conn:
            conn.execute(
                """
                CREATE FUNCTION reject_resume_commit() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'private-synthetic detail' USING ERRCODE = '23514';
                END;
                $$;
                CREATE CONSTRAINT TRIGGER reject_resume_commit
                AFTER UPDATE ON vka_billing.accounts DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW WHEN (OLD.frozen AND NOT NEW.frozen)
                EXECUTE FUNCTION reject_resume_commit();
                """
            )
    before = resume_snapshot(state)
    prior_version = version - 1 if stage == "stale_version" else version
    argv, receipt = resume_cli_args(tmp_path, prior_version, 250)
    monkeypatch.setenv("VKA_DATABASE_URL", state._dsn)
    original_commit = psycopg.Connection.commit
    original_close = psycopg.Connection.close
    original_resume = BillingRepository.resume_account
    attempted = []
    acknowledged = []
    failures = []

    def fail_bump(conn, owner):
        assert state._account(conn, owner)["version"] == version + 1
        failures.append("precommit_error")
        raise psycopg.OperationalError("private-synthetic detail")

    def tracked_commit(conn):
        attempted.append(True)
        original_commit(conn)
        if stage == "ack_lost":
            raise psycopg.OperationalError("private-synthetic lost commit acknowledgement")
        acknowledged.append(conn)

    def interrupt_close(conn):
        if acknowledged == [conn] and not failures:
            failures.append("after_commit")
            raise KeyboardInterrupt
        original_close(conn)

    def interrupt_repository_return(repo, *args, **kwargs):
        result = original_resume(repo, *args, **kwargs)
        assert result["resumed"] and len(acknowledged) == 1
        failures.append("after_repository_return")
        raise KeyboardInterrupt

    def fail_receipt(*args):
        raise OSError("private-synthetic path")

    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Connection, "commit", tracked_commit)
        if stage == "precommit_error":
            patch.setattr(BillingRepository, "_bump", staticmethod(fail_bump))
        elif stage == "after_commit":
            patch.setattr(psycopg.Connection, "close", interrupt_close)
        elif stage == "after_repository_return":
            patch.setattr(BillingRepository, "resume_account", interrupt_repository_return)
        elif stage == "receipt_error":
            patch.setattr(billing_cli, "_write_resume_receipt", fail_receipt)
        assert billing_cli.main(argv) == exit_code

    assert len(attempted) == commits
    interrupted_stages = {"precommit_error", "after_commit", "after_repository_return"}
    assert failures == ([stage] if stage in interrupted_stages else [])
    assert not receipt.exists()
    stdout, stderr = capsys.readouterr()
    assert stdout == "" and message in stderr and "private-synthetic" not in stderr
    if exit_code in (3, 4):
        assert "no change was committed" not in stderr
        assert "Read billing state" in stderr and "Do not retry" in stderr
    after = resume_snapshot(state)
    if exit_code in (3, 4):
        assert after.pop("accounts") == [("owner", version + 1, 250, False)]
        assert before.pop("accounts") == [("owner", version, 1000, True)]
        assert after.pop("context") == [("owner", before.pop("context")[0][1] + 1)]
    assert after == before


def test_unknown_never_refunds_and_supports_manual_audited_reconcile(state):
    configure(state)
    admitted = admit(state)
    first = unknown(state, admitted)
    assert unknown(state, admitted) == first and first["state"] == "unknown"
    assert totals(state) == (0, 20, 0, 20)
    assert not guard(state, admitted["operation"]["response_id"])
    state.revoke("owner", "topic", 1)
    args = (
        "owner",
        first["operation_id"],
        "manual-receipt",
        "settle_usage",
        4,
        2,
        "Synthetic supplier receipt checked",
        "synthetic-operator",
    )
    result = state.reconcile(*args)
    assert result["actual_microusd"] == 8 and state.reconcile(*args) == result
    assert totals(state) == (8, 0, 8, 0)
    for key, code in (
        ("manual-receipt", "idempotency_conflict"),
        ("late-settlement", "operation_conflict"),
    ):
        with pytest.raises(BillingError, match=f"^{code}$"):
            settle(state, admitted, key=key)
    assert totals(state) == (8, 0, 8, 0)
    with pytest.raises(BillingError, match="^idempotency_conflict$"):
        state.reconcile(*args[:-1], "different-operator")
    with psycopg.connect(state._dsn) as conn:
        event = conn.execute("SELECT event FROM vka_billing.receipts").fetchone()[0]
        assert event["actor"] == "synthetic-operator" and event["reason"] == args[-2]


def test_proven_unbilled_release_is_unknown_only_and_keeps_audit(state):
    configure(state)
    admitted = admit(state)
    args = (
        "owner",
        admitted["operation"]["operation_id"],
        "release",
        "release_proven_unbilled",
        None,
        None,
        "Synthetic supplier ledger proves no charge",
        "synthetic-operator",
    )
    with pytest.raises(BillingError, match="^operation_conflict$"):
        state.reconcile(*args)
    unknown(state, admitted)
    result = state.reconcile(*args)
    assert result["state"] == "released" and result["actual_microusd"] == 0
    assert result["input_tokens"] is result["output_tokens"] is None
    assert totals(state) == (0, 0, 0, 0) and state.reconcile(*args) == result
    assert not guard(state, admitted["operation"]["response_id"])
    for key, code in (("release", "idempotency_conflict"), ("late-receipt", "operation_conflict")):
        with pytest.raises(BillingError, match=f"^{code}$"):
            settle(state, admitted, key=key)
    assert (
        state.operation_for_response("owner", "topic", admitted["operation"]["response_id"])
        == result
    )
    assert totals(state) == (0, 0, 0, 0)
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.receipts").fetchone()[0] == 1


def test_recover_then_cancel_revoke_and_late_usage_settles_once(state):
    configure(state)
    started = begin(state)
    admitted = admit(state, started)
    operation_id = admitted["operation"]["operation_id"]
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "UPDATE vka_billing.operations SET deadline_at=clock_timestamp() "
            "- interval '1 second' WHERE operation_id=%s",
            (operation_id,),
        )
    assert state.recover("owner") == 1
    assert (
        state.operation_for_response("owner", "topic", started["response"]["response_id"])["state"]
        == "unknown"
    )
    state.cancel("owner", "topic", started["response"]["response_id"])
    state.revoke("owner", "topic", 1)
    assert totals(state) == (0, 20, 0, 20)
    for token, it, ot, code in (
        (str(uuid4()), 4, 2, "authorization_denied"),
        (admitted["dispatch_token"], None, 2, "invalid_request"),
        (admitted["dispatch_token"], 4, None, "invalid_request"),
    ):
        with pytest.raises(BillingError, match=f"^{code}$"):
            state.settle("owner", operation_id, token, it, ot, "late-receipt")
    assert totals(state) == (0, 20, 0, 20)
    result = settle(state, admitted, key="late-receipt")
    assert result["state"] == "settled" and result["actual_microusd"] == 8
    assert totals(state) == (8, 0, 8, 0)
    assert settle(state, admitted, key="late-receipt") == result
    for key, it, code in (
        ("late-receipt", 5, "idempotency_conflict"),
        ("different-receipt", 4, "operation_conflict"),
    ):
        with pytest.raises(BillingError, match=f"^{code}$"):
            settle(state, admitted, it=it, key=key)
    with pytest.raises(BillingError, match="^operation_conflict$"):
        state.reconcile(
            "owner",
            operation_id,
            "manual-release",
            "release_proven_unbilled",
            None,
            None,
            "Synthetic late release must not apply",
            "operator",
        )
    assert totals(state) == (8, 0, 8, 0)
    assert not guard(state, started["response"]["response_id"])
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.receipts").fetchone()[0] == 1


@pytest.mark.parametrize("first_action", ["mark_unknown", "settle"])
def test_mark_unknown_and_settle_serialize_in_either_order(state, monkeypatch, first_action):
    configure(state)
    admitted = admit(state)
    locked, release, second_entered = Event(), Event(), Event()
    worker = local()
    original = state._owner

    def observed(conn, owner):
        if worker.position == "second":
            second_entered.set()
        revision = original(conn, owner)
        if worker.position == "first":
            locked.set()
            assert release.wait(3)
        return revision

    def attempt(position, action):
        worker.position = position
        try:
            if action == "settle":
                return settle(state, admitted)
            return unknown(state, admitted)
        except BillingError as exc:
            return exc.code

    with monkeypatch.context() as patch:
        patch.setattr(state, "_owner", observed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(attempt, "first", first_action)
            try:
                assert locked.wait(1)
                second = pool.submit(
                    attempt,
                    "second",
                    "settle" if first_action == "mark_unknown" else "mark_unknown",
                )
                assert second_entered.wait(1) and not second.done()
            finally:
                release.set()
            first_result, second_result = first.result(timeout=3), second.result(timeout=3)
    if first_action == "mark_unknown":
        assert first_result["state"] == "unknown" and second_result["state"] == "settled"
    else:
        assert first_result["state"] == "settled" and second_result == "operation_conflict"
    assert totals(state) == (8, 0, 8, 0)
    assert settle(state, admitted)["state"] == "settled"
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.receipts").fetchone()[0] == 1


def test_recover_bounded_persistent_unknown_preserves_original_month(state, monkeypatch):
    configure(state)
    real_now = datetime.now(timezone.utc)
    with monkeypatch.context() as patch:
        # Simulated DB clock crosses a UTC month; response deadline stays future.
        patch.setattr(state, "_now", lambda conn: real_now - timedelta(days=35))
        first, second = admit(state), admit(state)
    original_month = first["operation"]["month"]
    assert (
        datetime.fromisoformat(first["operation"]["created_at"])
        .astimezone(timezone.utc)
        .strftime("%Y-%m")
        == original_month
    )
    assert original_month != real_now.strftime("%Y-%m")
    assert totals(state) == (0, 0, 0, 40)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "UPDATE vka_billing.operations SET deadline_at=clock_timestamp() - interval '1 second'"
        )
    assert state.recover("owner", limit=1) == 1
    assert state.recover("owner") == 1 and state.recover("owner") == 0
    reopened = BillingRepository(state._dsn)
    assert all(r["state"] == "unknown" for r in reopened.operations("owner", "topic")["operations"])
    assert totals(state) == (0, 0, 0, 40)
    state.reconcile(
        "owner",
        first["operation"]["operation_id"],
        "manual",
        "settle_usage",
        4,
        2,
        "Synthetic old-month receipt",
        "operator",
    )
    assert totals(state) == (0, 0, 8, 20)
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute(
            "SELECT spent,reserved FROM vka_billing.months WHERE month=%s", (original_month,)
        ).fetchone() == (8, 20)
    assert second["operation"]["month"] == original_month


def test_admission_failure_rolls_back_intent_and_all_balances(state):
    configure(state)
    started = begin(state)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_billing.reject_balance() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'private injected data'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_balance BEFORE UPDATE ON vka_billing.grants "
            "FOR EACH ROW EXECUTE FUNCTION vka_billing.reject_balance()"
        )
    with pytest.raises(BillingError, match="^operation_failed$"):
        admit(state, started)
    assert totals(state) == (0, 0, 0, 0)
    assert (
        state.operation_for_response("owner", "topic", started["response"]["response_id"]) is None
    )
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.months").fetchone()[0] == 0
        conn.execute("DROP TRIGGER reject_balance ON vka_billing.grants")
    assert admit(state, started)["created"]


@pytest.mark.parametrize("manual", [False, True])
def test_receipt_failure_rolls_back_settlement_or_reconcile(state, manual):
    configure(state)
    admitted = admit(state)
    if manual:
        unknown(state, admitted)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "CREATE FUNCTION vka_billing.reject_receipt() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'private injected data'; END $$"
        )
        conn.execute(
            "CREATE TRIGGER reject_receipt BEFORE INSERT ON vka_billing.receipts "
            "FOR EACH ROW EXECUTE FUNCTION vka_billing.reject_receipt()"
        )

    def complete():
        if manual:
            return state.reconcile(
                "owner",
                admitted["operation"]["operation_id"],
                "manual",
                "settle_usage",
                10000,
                5000,
                "Synthetic proof",
                "operator",
            )
        return settle(state, admitted, it=10000, ot=5000)

    with pytest.raises(BillingError, match="^operation_failed$"):
        complete()
    assert totals(state) == (0, 20, 0, 20) and not state.summary("owner", "topic")["frozen"]
    assert state.operation_for_response("owner", "topic", admitted["operation"]["response_id"])[
        "state"
    ] == ("unknown" if manual else "dispatching")
    with psycopg.connect(state._dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.receipts").fetchone()[0] == 0
        conn.execute("DROP TRIGGER reject_receipt ON vka_billing.receipts")
    assert complete()["overrun"]


def test_public_pagination_owner_topic_isolation_deleted_response_survives(state):
    configure(state)
    admitted = [admit(state) for _ in range(3)]
    rows, after = [], None
    for _ in range(3):
        page = state.operations("owner", "topic", after=after, limit=1)
        rows.extend(page["operations"])
        after = page["next_after"]
    assert after is None and len({r["operation_id"] for r in rows}) == 3
    assert state.operations("other", "topic")["operations"] == []
    assert state.operations("owner", "other")["operations"] == []
    first = admitted[0]
    rid = first["operation"]["response_id"]
    response = state.get_response("owner", "topic", rid)
    state.delete_conversation("owner", "topic", response["conversation_id"])
    assert state.operation_for_response("other", "topic", rid) is None
    assert state.operation_for_response("owner", "other", rid) is None
    assert state.operation_for_response("owner", "topic", rid) == first["operation"]
    serialized = json.dumps(rows)
    for item in admitted:
        assert item["dispatch_token"] not in serialized
    assert "合成问题" not in serialized and "dispatch_token" not in serialized
    assert "payload_sha256" not in serialized


@pytest.mark.parametrize("stage", ["admit", "settle", "reconcile"])
def test_lost_commit_acknowledgement_recovers_original_operation_once(state, monkeypatch, stage):
    configure(state)
    started = begin(state)
    admitted = None if stage == "admit" else admit(state, started)
    if stage == "reconcile":
        unknown(state, admitted)
    original = state._transaction

    @contextmanager
    def lost_ack():
        with original() as conn:
            yield conn
        # Commit succeeded; the caller did not receive its acknowledgement.
        raise BillingError("operation_failed")

    def manual():
        return state.reconcile(
            "owner",
            admitted["operation"]["operation_id"],
            "manual",
            "settle_usage",
            4,
            2,
            "Synthetic verified receipt",
            "operator",
        )

    with monkeypatch.context() as patch:
        patch.setattr(state, "_transaction", lost_ack)
        with pytest.raises(BillingError, match="^operation_failed$"):
            if stage == "admit":
                # Explicit args avoid applying the simulated failure to helper reads.
                state.admit(
                    "owner",
                    "topic",
                    started["response"]["response_id"],
                    started["token"],
                    None,
                    1,
                    1,
                    "synthetic-model",
                    "f" * 64,
                    ["question"],
                    10,
                    5,
                )
            elif stage == "settle":
                settle(state, admitted)
            else:
                manual()
    operation = state.operation_for_response("owner", "topic", started["response"]["response_id"])
    assert len(state.operations("owner", "topic")["operations"]) == 1
    if stage == "admit":
        assert operation["state"] == "dispatching"
        assert admit(state, started) == {"created": False, "operation": operation}
        assert totals(state) == (0, 20, 0, 20)
    else:
        assert operation["state"] == "settled" and totals(state) == (8, 0, 8, 0)
        assert (settle(state, admitted) if stage == "settle" else manual()) == operation


@pytest.mark.parametrize(
    "case,code",
    [
        ("checksum", "migration_checksum"),
        ("unknown", "migration_unknown"),
        ("unrecognized", "migration_unrecognized"),
    ],
)
def test_migration_drift_fails_closed(state, case, code):
    with psycopg.connect(state._dsn) as conn:
        if case == "checksum":
            conn.execute("UPDATE vka_billing.migrations SET checksum='synthetic-wrong'")
        elif case == "unknown":
            conn.execute(
                "INSERT INTO vka_billing.migrations VALUES ('999_unknown.sql','synthetic')"
            )
        else:
            conn.execute("DELETE FROM vka_billing.migrations")
    with pytest.raises(BillingError, match=f"^{code}$"):
        state.migrate()


def test_real_active_snapshot_cannot_be_omitted_or_used_after_source_change(state):
    index = IndexRepository(state._dsn)
    text = "合成资料"
    profile = dict(
        profile_id="billing-synthetic",
        model_revision="synthetic",
        assets_sha256="a" * 64,
        dimension=1024,
        preprocessing="synthetic",
    )
    document = dict(
        source_id="synthetic",
        version_sha256=sha256(text.encode()).hexdigest(),
        expected_current_sha256=None,
        normalized_text=text,
        chunker_id="span-v1",
        chunks=[
            dict(
                key="synthetic",
                ordinal=0,
                start=0,
                end=len(text),
                text=text,
                vector=[1.0] + [0.0] * 1023,
            )
        ],
    )
    receipt = index.ingest("owner", "topic", profile, [document], "synthetic-batch")
    activated = index.activate(
        "owner",
        "topic",
        receipt["generation_id"],
        profile["profile_id"],
        index.status("owner", "topic")["index_revision"],
    )
    snapshot = {key: activated[key] for key in ("generation_id", "index_revision", "data_revision")}
    configure(state)
    started = begin(state)
    with pytest.raises(BillingError, match="^snapshot_changed$"):
        admit(state, started)
    accepted = admit(state, started, snapshot=snapshot)
    assert accepted["operation"]["snapshot"] == snapshot
    stale = begin(state)
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "UPDATE vka_vector.scopes SET data_revision=data_revision+1 "
            "WHERE owner_id='owner' AND scope_id='topic'"
        )
    with pytest.raises(BillingError, match="^snapshot_changed$"):
        admit(state, stale, snapshot=snapshot)
    assert totals(state) == (0, 20, 0, 20)


def test_guard_expiration_and_no_model_operation(state):
    configure(state)
    started = begin(state)
    assert guard(state, started["response"]["response_id"])
    admitted = admit(state, started)
    settle(state, admitted)
    assert guard(state, started["response"]["response_id"])
    with psycopg.connect(state._dsn) as conn:
        conn.execute(
            "UPDATE vka_billing.grants SET expires_at=clock_timestamp() - interval '1 second'"
        )
    assert not guard(state, started["response"]["response_id"])


def test_context_bound_maximum_1048576_is_accepted(state):
    configure(
        state,
        input_token_limit=1_048_576,
        monthly_limit_microusd=10**12,
        topic_limit_microusd=10**12,
        call_limit_microusd=10**12,
    )
    result = admit(state, input_tokens_bound=1_048_576)
    assert result["operation"]["reserved_microusd"] == 1_048_586


def test_actual_estimate_above_bigint_is_exact_and_freezes(state):
    configure(state)
    admitted = admit(state)
    usage = 2**63 - 2
    result = settle(state, admitted, it=usage, ot=usage)
    assert result["actual_microusd"] == usage * 3
    assert totals(state) == (usage * 3, 0, usage * 3, 0)
    assert result["overrun"] and state.summary("owner", "topic")["frozen"]


def test_reanswer_denies_replaced_grant_before_dispatch(state, pg_dsn):
    configure(state)
    configure(state, call_limit_microusd=900)
    started = begin(state)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute(
            "UPDATE vka_chat.responses SET key=%s WHERE response_id=%s",
            (f"research-reanswer:{uuid4()}:1:2", started["response"]["response_id"]),
        )
    with pytest.raises(BillingError, match="authorization_denied"):
        admit(state, started)
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_billing.operations").fetchone() == (0,)
