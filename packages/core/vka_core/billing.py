"""Explicit authorization and USD ledger; no model/network calls or auto-refunds.

All writers serialize on ChatRepository._owner, then _scope when needed, then
ledger/response rows. Owner month totals and lifetime topic totals are separate.
Only the successful creator of an admit intent receives its dispatch token.
An uncertain commit must be recovered by response ID, never by dispatching again.
"""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
from hashlib import sha256
from importlib.resources import files
from typing import Literal
from uuid import uuid4

from psycopg import Error as PsycopgError
from psycopg.types.json import Jsonb

from vka_core.chat_store import (
    ChatError,
    ChatRepository,
    _identifier,
    _key,
    _number,
    _snapshot,
    _text,
    _uuid,
)
from vka_core.queue import QueueError

_DATA = frozenset({"question", "evidence", "history", "topic_memory", "profile_memory"})
_MAX_MONTHLY_LIMIT_MICROUSD = 10**12  # accounts.monthly_limit_microusd constraint
_SPEC = frozenset(
    {
        "provider",
        "model_id",
        "endpoint",
        "price_version",
        "input_price_microusd_per_million",
        "output_price_microusd_per_million",
        "monthly_limit_microusd",
        "topic_limit_microusd",
        "call_limit_microusd",
        "input_token_limit",
        "output_token_limit",
        "allowed_data",
        "expires_at",
    }
)
_ERRORS = frozenset(
    {
        "invalid_request",
        "operation_failed",
        "commit_unknown",
        "not_found",
        "version_conflict",
        "idempotency_conflict",
        "authorization_denied",
        "budget_exceeded",
        "account_frozen",
        "response_ineligible",
        "context_changed",
        "snapshot_changed",
        "operation_conflict",
        "migration_missing",
        "migration_unknown",
        "migration_checksum",
        "migration_unrecognized",
    }
)


class BillingError(ChatError):
    """Only static codes escape, including failures from the inherited repository."""

    def __init__(self, code="operation_failed"):
        self.code = code if isinstance(code, str) and code in _ERRORS else "operation_failed"
        QueueError.__init__(self, self.code)


@dataclass
class AccountResumeCommit:
    """Per-request status shared with the operator command before the repository returns."""

    status: Literal["not_committed", "unknown", "committed"] = "not_committed"


def _boundary(method):
    @wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except BillingError:
            raise
        except ChatError as exc:
            raise BillingError(exc.code) from None
        except PsycopgError:
            raise BillingError("operation_failed") from None

    return call


def _commit_account_resume(conn, outcome):
    """Separate a server rejection from the loss of a COMMIT response."""
    outcome.status = "unknown"
    try:
        conn.commit()
    except (Exception, KeyboardInterrupt) as exc:
        sqlstate = exc.sqlstate if isinstance(exc, PsycopgError) else None
        if (
            sqlstate
            and not sqlstate.startswith("08")
            and sqlstate != "40003"
            and exc.diag.severity_nonlocalized == "ERROR"
        ):
            outcome.status = "not_committed"
            raise BillingError("operation_failed") from None
        raise BillingError("commit_unknown") from None
    else:
        outcome.status = "committed"
    finally:
        # The outer connection context sees a closed connection and sends no COMMIT/ROLLBACK.
        conn.close()


def _ascii(value):
    return _key(value)


def _private_receipt_key(owner, key):
    # Non-ASCII prefix cannot be supplied through the public ASCII key contract.
    # Keep owner-wide retry identity without retaining its original free text.
    return "purged·" + sha256((owner + "\0" + key).encode("utf-8")).hexdigest()


def _kinds(value):
    if (
        not isinstance(value, (list, tuple))
        or not 1 <= len(value) <= len(_DATA)
        or any(not isinstance(v, str) or v not in _DATA for v in value)
        or len(set(value)) != len(value)
    ):
        raise BillingError("invalid_request")
    return sorted(value)


def _policy(spec):
    if not isinstance(spec, dict) or set(spec) != _SPEC:
        raise BillingError("invalid_request")
    value = dict(spec)
    if value["provider"] != "deepseek" or value["endpoint"] != "https://api.deepseek.com":
        raise BillingError("invalid_request")
    for field in ("model_id", "price_version"):
        value[field] = _ascii(value[field])
    for field in (
        "input_price_microusd_per_million",
        "output_price_microusd_per_million",
        "topic_limit_microusd",
        "call_limit_microusd",
    ):
        _number(value[field], 1, 10**12)
    _number(value["monthly_limit_microusd"], 1, _MAX_MONTHLY_LIMIT_MICROUSD)
    _number(value["input_token_limit"], 1, 1_048_576)
    _number(value["output_token_limit"], 1, 8192)
    value["allowed_data"] = _kinds(value["allowed_data"])
    expiry = value["expires_at"]
    try:
        if isinstance(expiry, str) and len(expiry) <= 64:
            expiry = datetime.fromisoformat(expiry)
        if not isinstance(expiry, datetime) or expiry.utcoffset() is None:
            raise ValueError
        expiry = expiry.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if not now < expiry <= now + timedelta(days=31):
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise BillingError("invalid_request") from None
    value["expires_at"] = expiry.isoformat()
    return value


def _cost(spec, input_tokens, output_tokens):
    # Estimate at frozen prices, rounding each component up without floats.
    # This is not a claim about the supplier's final invoice or cache discounts.
    return sum(
        (count * spec[f"{kind}_price_microusd_per_million"] + 999_999) // 1_000_000
        for kind, count in (("input", input_tokens), ("output", output_tokens))
    )


def _public(row):
    """Explicit allowlist: no execution/dispatch token, payload hash or prompt."""
    value = {
        k: row[k]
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
    for k in ("operation_id", "response_id"):
        value[k] = str(row[k])
    for k in ("reserved_microusd", "actual_microusd"):
        value[k] = None if row[k] is None else int(row[k])
    for k in ("created_at", "updated_at", "deadline_at"):
        value[k] = row[k].isoformat()
    return value


class BillingRepository(ChatRepository):
    @_boundary
    def __init__(self, dsn):
        super().__init__(dsn)

    @contextmanager
    def _transaction(self):
        try:
            with super()._transaction() as conn:
                yield conn
        except BillingError:
            raise
        except ChatError as exc:
            raise BillingError(exc.code) from None

    def migrate(self):
        """Only this schema; callers must explicitly migrate chat/vector first."""
        resources = sorted(
            (
                p
                for p in files("vka_core").joinpath("billing_sql").iterdir()
                if p.name.endswith(".sql")
            ),
            key=lambda p: p.name,
        )
        if not resources:
            raise BillingError("migration_missing")
        with self._transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(846271930132)")
            exists = conn.execute("SELECT to_regnamespace('vka_billing') AS schema").fetchone()[
                "schema"
            ]
            if exists is None:
                conn.execute("CREATE SCHEMA vka_billing")
                conn.execute(
                    "CREATE TABLE vka_billing.migrations "
                    "(version text PRIMARY KEY, checksum text NOT NULL)"
                )
            applied = {
                r["version"]: r["checksum"]
                for r in conn.execute("SELECT version,checksum FROM vka_billing.migrations")
            }
            if exists is not None and not applied:
                raise BillingError("migration_unrecognized")
            if applied.keys() - {p.name for p in resources}:
                raise BillingError("migration_unknown")
            for resource in resources:
                statement = resource.read_text(encoding="utf-8")
                checksum = sha256(statement.encode("utf-8")).hexdigest()
                if resource.name in applied:
                    if applied[resource.name] != checksum:
                        raise BillingError("migration_checksum")
                    continue
                conn.execute(statement)
                conn.execute(
                    "INSERT INTO vka_billing.migrations VALUES (%s,%s)", (resource.name, checksum)
                )

    @staticmethod
    def _now(conn):
        return conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]

    @staticmethod
    def _account(conn, owner):
        return conn.execute(
            "SELECT * FROM vka_billing.accounts WHERE owner_id=%s FOR UPDATE", (owner,)
        ).fetchone()

    @staticmethod
    def _grant(conn, owner, topic):
        return conn.execute(
            "SELECT * FROM vka_billing.grants WHERE owner_id=%s AND topic_id=%s FOR UPDATE",
            (owner, topic),
        ).fetchone()

    @staticmethod
    def _operation(conn, owner, operation_id):
        row = conn.execute(
            "SELECT * FROM vka_billing.operations WHERE owner_id=%s AND operation_id=%s FOR UPDATE",
            (owner, operation_id),
        ).fetchone()
        if row is None:
            raise BillingError("not_found")
        return row

    def _summary(self, conn, owner, topic):
        month = self._now(conn).astimezone(timezone.utc).strftime("%Y-%m")
        account = self._account(conn, owner)
        grant = self._grant(conn, owner, topic)
        totals = conn.execute(
            "SELECT spent,reserved FROM vka_billing.months WHERE owner_id=%s AND month=%s",
            (owner, month),
        ).fetchone()
        return {
            "month": month,
            "owner_version": account["version"] if account else 0,
            "monthly_limit_microusd": account["monthly_limit_microusd"] if account else None,
            "spent": int(totals["spent"]) if totals else 0,
            "reserved": int(totals["reserved"]) if totals else 0,
            "frozen": account["frozen"] if account else False,
            "grant": {"version": grant["version"], "active": grant["active"], "spec": grant["spec"]}
            if grant
            else None,
            "topic_spent": int(grant["spent"]) if grant else 0,
            "topic_reserved": int(grant["reserved"]) if grant else 0,
        }

    @_boundary
    def summary(self, owner, topic):
        owner, topic = map(_identifier, (owner, topic))
        with self._transaction() as conn:
            # A coherent summary shares the same owner serialization as writers.
            # This may initialize owner_context, never a policy or budget account.
            self._owner(conn, owner)
            return self._summary(conn, owner, topic)

    @_boundary
    def put_policy(self, owner, topic, spec, expected_owner_version, expected_grant_version):
        owner, topic = map(_identifier, (owner, topic))
        spec = _policy(spec)
        _number(expected_owner_version)
        _number(expected_grant_version)
        with self._transaction() as conn:
            self._owner(conn, owner)
            self._scope(conn, owner, topic)
            account = self._account(conn, owner)
            grant = self._grant(conn, owner, topic)
            av, gv = account["version"] if account else 0, grant["version"] if grant else 0
            if (
                av == expected_owner_version + 1
                and gv == expected_grant_version + 1
                and grant
                and grant["active"]
                and grant["spec"] == spec
                and account["monthly_limit_microusd"] == spec["monthly_limit_microusd"]
            ):
                return self._summary(conn, owner, topic)
            if av != expected_owner_version or gv != expected_grant_version:
                raise BillingError("version_conflict")
            if datetime.fromisoformat(spec["expires_at"]) <= self._now(conn):
                raise BillingError("authorization_denied")
            conn.execute(
                "INSERT INTO vka_billing.accounts(owner_id,version,monthly_limit_microusd) "
                "VALUES (%s,1,%s) ON CONFLICT(owner_id) DO UPDATE SET "
                "version=vka_billing.accounts.version+1,"
                "monthly_limit_microusd=EXCLUDED.monthly_limit_microusd",
                (owner, spec["monthly_limit_microusd"]),
            )
            conn.execute(
                "INSERT INTO vka_billing.grants(owner_id,topic_id,version,active,spec,expires_at) "
                "VALUES (%s,%s,1,true,%s,%s) ON CONFLICT(owner_id,topic_id) DO UPDATE SET "
                "version=vka_billing.grants.version+1,active=true,spec=EXCLUDED.spec,"
                "expires_at=EXCLUDED.expires_at",
                (owner, topic, Jsonb(spec), datetime.fromisoformat(spec["expires_at"])),
            )
            self._bump(conn, owner)
            return self._summary(conn, owner, topic)

    @_boundary
    def revoke(self, owner, topic, expected_grant_version):
        owner, topic = map(_identifier, (owner, topic))
        _number(expected_grant_version)
        with self._transaction() as conn:
            self._owner(conn, owner)
            self._scope(conn, owner, topic)
            grant = self._grant(conn, owner, topic)
            if not grant:
                raise BillingError("not_found")
            if not grant["active"] and grant["version"] == expected_grant_version + 1:
                return self._summary(conn, owner, topic)
            if not grant["active"] or grant["version"] != expected_grant_version:
                raise BillingError("version_conflict")
            conn.execute(
                "UPDATE vka_billing.grants SET active=false,version=version+1 "
                "WHERE owner_id=%s AND topic_id=%s",
                (owner, topic),
            )
            conn.execute(
                "UPDATE vka_billing.accounts SET version=version+1 WHERE owner_id=%s", (owner,)
            )
            self._bump(conn, owner)
            return self._summary(conn, owner, topic)

    @_boundary
    def resume_account(
        self,
        owner,
        expected_owner_version,
        monthly_limit_microusd,
        confirmation,
        *,
        commit_outcome: AccountResumeCommit | None = None,
    ):
        """Explicitly unfreeze an account with no live grants or unsettled balance."""
        owner = _identifier(owner)
        _number(expected_owner_version)
        _number(monthly_limit_microusd, 1, _MAX_MONTHLY_LIMIT_MICROUSD)
        phrase = f"RESUME_BILLING:{owner}:{expected_owner_version}:{monthly_limit_microusd}"
        if type(confirmation) is not str or confirmation != phrase:
            raise BillingError("invalid_request")
        if commit_outcome is None:
            commit_outcome = AccountResumeCommit()

        with self._transaction() as conn:
            self._owner(conn, owner)
            account = self._account(conn, owner)
            if account is None:
                raise BillingError("not_found")
            if account["version"] != expected_owner_version:
                raise BillingError("version_conflict")
            if not account["frozen"]:
                raise BillingError("authorization_denied")

            month = self._now(conn).astimezone(timezone.utc).strftime("%Y-%m")
            blockers = conn.execute(
                "SELECT EXISTS (SELECT FROM vka_billing.grants "
                "WHERE owner_id=%(owner)s AND active) AS active_grant, "
                "EXISTS (SELECT FROM vka_billing.operations WHERE owner_id=%(owner)s "
                "AND state IN ('dispatching','unknown')) AS pending_operation, "
                "EXISTS (SELECT FROM vka_billing.grants WHERE owner_id=%(owner)s AND reserved<>0) "
                "OR EXISTS (SELECT FROM vka_billing.months "
                "WHERE owner_id=%(owner)s AND reserved<>0) AS reserved_balance, "
                "EXISTS (SELECT FROM vka_billing.months WHERE owner_id=%(owner)s "
                "AND month=%(month)s AND spent+reserved>%(limit)s) AS budget_exceeded",
                {"owner": owner, "month": month, "limit": monthly_limit_microusd},
            ).fetchone()
            if blockers["active_grant"]:
                raise BillingError("authorization_denied")
            if blockers["pending_operation"] or blockers["reserved_balance"]:
                raise BillingError("operation_conflict")
            if blockers["budget_exceeded"]:
                raise BillingError("budget_exceeded")

            updated = conn.execute(
                "UPDATE vka_billing.accounts SET frozen=false,monthly_limit_microusd=%s,"
                "version=version+1 WHERE owner_id=%s AND version=%s AND frozen "
                "RETURNING version,monthly_limit_microusd",
                (monthly_limit_microusd, owner, expected_owner_version),
            ).fetchone()
            if updated is None:
                raise BillingError("version_conflict")
            self._bump(conn, owner)
            receipt = {
                "owner_id": owner,
                "previous_owner_version": expected_owner_version,
                "owner_version": updated["version"],
                "monthly_limit_microusd": updated["monthly_limit_microusd"],
                "resumed": True,
            }
            _commit_account_resume(conn, commit_outcome)
            return receipt

    @_boundary
    def admit(
        self,
        owner,
        topic,
        response_id,
        token,
        snapshot,
        context_revision,
        grant_version,
        model_id,
        payload_sha256,
        data_kinds,
        input_tokens_bound,
        output_tokens_bound,
    ):
        owner, topic = map(_identifier, (owner, topic))
        response_id, token = _uuid(response_id), _uuid(token)
        snapshot = _snapshot(snapshot)
        _number(context_revision)
        _number(grant_version, 1)
        model_id = _ascii(model_id)
        if not isinstance(payload_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", payload_sha256):
            raise BillingError("invalid_request")
        data_kinds = _kinds(data_kinds)
        _number(input_tokens_bound, 1, 1_048_576)
        _number(output_tokens_bound, 1, 8192)
        with self._transaction() as conn:
            revision = self._owner(conn, owner)
            scope = self._scope(conn, owner, topic)
            existing = conn.execute(
                "SELECT * FROM vka_billing.operations WHERE owner_id=%s AND topic_id=%s "
                "AND response_id=%s",
                (owner, topic, response_id),
            ).fetchone()
            if existing:
                return {"created": False, "operation": _public(existing)}
            row = self._response(conn, owner, topic, response_id)
            account, grant = self._account(conn, owner), self._grant(conn, owner, topic)
            now = self._now(conn)
            if row["state"] != "running" or row["token"] != token or row["deadline_at"] <= now:
                raise BillingError("response_ineligible")
            if revision != context_revision or row["context_revision"] != revision:
                raise BillingError("context_changed")
            if (
                snapshot is None and scope["active_generation_id"] is not None
            ) or not self._matches(scope, snapshot):
                raise BillingError("snapshot_changed")
            if (
                not account
                or not grant
                or not grant["active"]
                or grant["expires_at"] <= now
                or grant["version"] != grant_version
                or (
                    row["key"].startswith("research-reanswer:")
                    and row["key"].split(":")[2:3] != [str(grant_version)]
                )
                or grant["spec"]["model_id"] != model_id
                or grant["spec"]["provider"] != "deepseek"
                or grant["spec"]["endpoint"] != "https://api.deepseek.com"
                or not set(data_kinds) <= set(grant["spec"]["allowed_data"])
                or input_tokens_bound > grant["spec"]["input_token_limit"]
                or output_tokens_bound > grant["spec"]["output_token_limit"]
            ):
                raise BillingError("authorization_denied")
            if account["frozen"]:
                raise BillingError("account_frozen")
            spec = grant["spec"]
            reserved = _cost(spec, input_tokens_bound, output_tokens_bound)
            month = now.astimezone(timezone.utc).strftime("%Y-%m")
            conn.execute(
                "INSERT INTO vka_billing.months(owner_id,month) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                (owner, month),
            )
            totals = conn.execute(
                "SELECT * FROM vka_billing.months WHERE owner_id=%s AND month=%s FOR UPDATE",
                (owner, month),
            ).fetchone()
            if (
                reserved > spec["call_limit_microusd"]
                or totals["spent"] + totals["reserved"] + reserved
                > account["monthly_limit_microusd"]
                or grant["spent"] + grant["reserved"] + reserved > spec["topic_limit_microusd"]
            ):
                raise BillingError("budget_exceeded")
            operation_id, dispatch_token = uuid4(), uuid4()
            operation = conn.execute(
                "INSERT INTO vka_billing.operations(operation_id,owner_id,topic_id,response_id,"
                "dispatch_token,month,grant_version,spec,payload_sha256,data_kinds,snapshot,"
                "context_revision,input_tokens_bound,output_tokens_bound,reserved_microusd,"
                "state,deadline_at,created_at,updated_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
                "'dispatching',%s,%s,%s) RETURNING *",
                (
                    operation_id,
                    owner,
                    topic,
                    response_id,
                    dispatch_token,
                    month,
                    grant_version,
                    Jsonb(spec),
                    payload_sha256,
                    Jsonb(data_kinds),
                    Jsonb(snapshot) if snapshot is not None else None,
                    context_revision,
                    input_tokens_bound,
                    output_tokens_bound,
                    reserved,
                    row["deadline_at"],
                    now,
                    now,
                ),
            ).fetchone()
            self._balance(conn, operation, 0, reserved)
            return {
                "created": True,
                "operation": _public(operation),
                "dispatch_token": str(dispatch_token),
            }

    @staticmethod
    def _balance(conn, operation, spent_delta, reserved_delta):
        conn.execute(
            "UPDATE vka_billing.months SET spent=spent+%s,reserved=reserved+%s "
            "WHERE owner_id=%s AND month=%s",
            (spent_delta, reserved_delta, operation["owner_id"], operation["month"]),
        )
        conn.execute(
            "UPDATE vka_billing.grants SET spent=spent+%s,reserved=reserved+%s "
            "WHERE owner_id=%s AND topic_id=%s",
            (spent_delta, reserved_delta, operation["owner_id"], operation["topic_id"]),
        )

    @staticmethod
    def _receipt(conn, owner, operation_id, receipt_key, event):
        previous = conn.execute(
            "SELECT * FROM vka_billing.receipts WHERE owner_id=%s AND receipt_key=ANY(%s)",
            (owner, [receipt_key, _private_receipt_key(owner, receipt_key)]),
        ).fetchone()
        if previous:
            if previous["operation_id"] != operation_id or previous["event"] != event:
                raise BillingError("idempotency_conflict")
            return True
        return False

    def _complete(self, conn, operation, receipt_key, event):
        if self._privacy_closed(conn, operation):
            receipt_key = _private_receipt_key(operation["owner_id"], receipt_key)
        release = event["action"] == "release_proven_unbilled"
        it, ot = event["input_tokens"], event["output_tokens"]
        actual = 0 if release else _cost(operation["spec"], it, ot)
        overrun = not release and (
            it > operation["input_tokens_bound"]
            or ot > operation["output_tokens_bound"]
            or actual > operation["reserved_microusd"]
        )
        self._balance(conn, operation, actual, -operation["reserved_microusd"])
        if overrun:
            conn.execute(
                "UPDATE vka_billing.accounts SET frozen=true WHERE owner_id=%s",
                (operation["owner_id"],),
            )
        row = conn.execute(
            "UPDATE vka_billing.operations SET state=%s,input_tokens=%s,output_tokens=%s,"
            "actual_microusd=%s,overrun=%s,updated_at=clock_timestamp() "
            "WHERE operation_id=%s RETURNING *",
            (
                "released" if release else "settled",
                it,
                ot,
                actual,
                overrun,
                operation["operation_id"],
            ),
        ).fetchone()
        conn.execute(
            "INSERT INTO vka_billing.receipts(owner_id,receipt_key,operation_id,event) "
            "VALUES (%s,%s,%s,%s)",
            (operation["owner_id"], receipt_key, operation["operation_id"], Jsonb(event)),
        )
        return _public(row)

    @staticmethod
    def _privacy_closed(conn, operation):
        row = conn.execute(
            "SELECT privacy_purged FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s",
            (operation["owner_id"], operation["topic_id"]),
        ).fetchone()
        return bool(row and row["privacy_purged"])

    @_boundary
    def settle(self, owner, operation_id, dispatch_token, input_tokens, output_tokens, receipt_key):
        """Accept known usage even after recovery or an uncertain dispatch outcome."""
        owner, operation_id = _identifier(owner), _uuid(operation_id)
        dispatch_token, receipt_key = _uuid(dispatch_token), _ascii(receipt_key)
        _number(input_tokens)
        _number(output_tokens)
        event = {
            "action": "settle_usage",
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        with self._transaction() as conn:
            self._owner(conn, owner)
            operation = self._operation(conn, owner, operation_id)
            if operation["dispatch_token"] != dispatch_token:
                raise BillingError("authorization_denied")
            if self._receipt(conn, owner, operation_id, receipt_key, event):
                return _public(operation)
            if operation["state"] not in ("dispatching", "unknown"):
                raise BillingError("operation_conflict")
            return self._complete(conn, operation, receipt_key, event)

    @_boundary
    def mark_unknown(self, owner, operation_id, dispatch_token):
        owner, operation_id = _identifier(owner), _uuid(operation_id)
        dispatch_token = _uuid(dispatch_token)
        with self._transaction() as conn:
            self._owner(conn, owner)
            operation = self._operation(conn, owner, operation_id)
            if operation["dispatch_token"] != dispatch_token:
                raise BillingError("authorization_denied")
            if operation["state"] == "unknown":
                return _public(operation)
            if operation["state"] != "dispatching":
                raise BillingError("operation_conflict")
            return _public(
                conn.execute(
                    "UPDATE vka_billing.operations SET state='unknown',"
                    "updated_at=clock_timestamp() "
                    "WHERE operation_id=%s RETURNING *",
                    (operation_id,),
                ).fetchone()
            )

    @_boundary
    def recover(self, owner, limit=100):
        owner = _identifier(owner)
        _number(limit, 1, 100)
        with self._transaction() as conn:
            self._owner(conn, owner)
            rows = conn.execute(
                "SELECT operation_id FROM vka_billing.operations WHERE owner_id=%s "
                "AND state='dispatching' AND deadline_at<=clock_timestamp() "
                "ORDER BY deadline_at,operation_id FOR UPDATE LIMIT %s",
                (owner, limit),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE vka_billing.operations SET state='unknown',"
                    "updated_at=clock_timestamp() WHERE operation_id=%s",
                    (row["operation_id"],),
                )
            return len(rows)

    @_boundary
    def operation_for_response(self, owner, topic, response_id):
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM vka_billing.operations WHERE owner_id=%s "
                "AND topic_id=%s AND response_id=%s",
                (owner, topic, response_id),
            ).fetchone()
            return _public(row) if row else None

    @_boundary
    def operations(self, owner, topic, after=None, limit=50):
        owner, topic = map(_identifier, (owner, topic))
        after = None if after is None else _uuid(after)
        _number(limit, 1, 100)
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM vka_billing.operations WHERE owner_id=%s AND topic_id=%s "
                "AND (%s::uuid IS NULL OR operation_id>%s::uuid) ORDER BY operation_id LIMIT %s",
                (owner, topic, after, after, limit + 1),
            ).fetchall()
            return {
                "operations": [_public(r) for r in rows[:limit]],
                "next_after": str(rows[limit - 1]["operation_id"]) if len(rows) > limit else None,
            }

    @_boundary
    def reconcile(
        self, owner, operation_id, receipt_key, action, input_tokens, output_tokens, reason, actor
    ):
        owner, operation_id = _identifier(owner), _uuid(operation_id)
        receipt_key = _ascii(receipt_key)
        reason, actor = _text(reason, 2000, 8000), _text(actor, 128, 512)
        if action == "settle_usage":
            _number(input_tokens)
            _number(output_tokens)
        elif (
            action != "release_proven_unbilled"
            or input_tokens is not None
            or output_tokens is not None
        ):
            raise BillingError("invalid_request")
        event = {
            "action": action,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "reason": reason,
            "actor": actor,
        }
        with self._transaction() as conn:
            self._owner(conn, owner)
            operation = self._operation(conn, owner, operation_id)
            if self._privacy_closed(conn, operation):
                # A closed topic may settle money, but cannot regain private prose.
                # New receipts explicitly bind numerical facts only. Historical
                # receipts redacted by purge retain their earlier retry conflict.
                event = {
                    "action": action,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "privacy_redacted": True,
                    "reconciliation_policy": "numeric-only-v1",
                }
            if self._receipt(conn, owner, operation_id, receipt_key, event):
                return _public(operation)
            if operation["state"] != "unknown":
                raise BillingError("operation_conflict")
            return self._complete(conn, operation, receipt_key, event)

    @_boundary
    def guard_result(self, conn, owner, topic, response_id):
        """Caller already holds owner/scope locks; does not open a transaction.

        No operation is allowed only for a local, model-free refusal. The caller
        remains responsible for enforcing that distinction in its finish hook.
        """
        owner, topic = map(_identifier, (owner, topic))
        response_id = _uuid(response_id)
        row = conn.execute(
            "SELECT o.state,o.grant_version,g.version,g.active,g.expires_at "
            "FROM vka_billing.operations o JOIN vka_billing.grants g "
            "USING(owner_id,topic_id) WHERE o.owner_id=%s AND o.topic_id=%s "
            "AND o.response_id=%s",
            (owner, topic, response_id),
        ).fetchone()
        return row is None or (
            row["state"] == "settled"
            and row["active"]
            and row["grant_version"] == row["version"]
            and row["expires_at"] > self._now(conn)
        )
