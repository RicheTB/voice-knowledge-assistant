"""Public chat orchestration: durable admission and accounting before disclosure."""

import asyncio
import hashlib
import json
from collections.abc import Mapping

from vka_core.billing import BillingRepository
from vka_core.chat_contracts import AnswerError
from vka_core.chat_stream import ChatStreamRepository
from vka_core.grounded_chat import GroundedChatService
from vka_core.provider_profiles import verify_policy_profile


class AuthorizedChatRepository(BillingRepository):
    def _finish_guard(self, conn, owner, topic, response_id, result):
        operation = conn.execute(
            "SELECT 1 FROM vka_billing.operations "
            "WHERE owner_id=%s AND topic_id=%s AND response_id=%s",
            (owner, topic, response_id),
        ).fetchone()
        if operation is None:
            return (
                result.get("model_id") is None
                and result.get("status") == "insufficient_evidence"
                and result.get("usage") == {"input_tokens": 0, "output_tokens": 0}
                and not result.get("citations")
            )
        return self.guard_result(conn, owner, topic, response_id)


def data_kinds(payload):
    kinds = {"question", "evidence"}
    if payload["history"] or payload.get("conversation_summary"):
        kinds.add("history")
    for memory in payload["memories"]:
        kinds.add("profile_memory" if memory["scope"] == "profile" else "topic_memory")
    return sorted(kinds)


class AuthorizedChatService(GroundedChatService):
    """Requires a billing repository whose finish guard executes in the chat transaction."""

    async def _validated_response(self, owner, topic, response):
        checked = await super()._validated_response(owner, topic, response)
        if checked["state"] == "succeeded" and isinstance(
            self.repository, AuthorizedChatRepository
        ):
            # Grant expiration advances time without changing the context revision.
            # Repeat the guard at each delivery/replay, not only at initial finish.
            reader = ChatStreamRepository(
                self.repository._dsn, result_guard=self.repository._finish_guard
            )
            current = await asyncio.to_thread(
                reader.snapshot, owner, topic, response["response_id"]
            )
            return current["response"]
        return checked

    async def _account(self, owner, admission, usage):
        if not isinstance(usage, Mapping) or any(
            type(usage.get(k)) is not int or not 0 <= usage[k] <= 2**63 - 2
            for k in ("input_tokens", "output_tokens")
        ):
            raise AnswerError("invalid_provider_response")
        receipt_key = (
            "usage-"
            + hashlib.sha256(
                json.dumps(
                    {
                        "operation_id": admission["operation"]["operation_id"],
                        "input": usage["input_tokens"],
                        "output": usage["output_tokens"],
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        )
        settlement = asyncio.create_task(
            self._db(
                "settle",
                owner,
                admission["operation"]["operation_id"],
                admission["dispatch_token"],
                usage["input_tokens"],
                usage["output_tokens"],
                receipt_key,
            )
        )
        try:
            await asyncio.shield(settlement)
        except asyncio.CancelledError:
            await self._settle(settlement)
            raise

    async def _unknown(self, owner, admission):
        if not admission["created"]:
            return
        task = asyncio.create_task(
            self._db(
                "mark_unknown",
                owner,
                admission["operation"]["operation_id"],
                admission["dispatch_token"],
            )
        )
        try:
            await self._settle(task)
        except Exception:
            # A committed dispatch intent keeps its full reserve if PG is down.
            # Explicit recovery can mark it unknown later; never refund or retry.
            pass

    async def _generate(self, owner, topic, response_id, token, snapshot, bundle):
        policy = await self._db("summary", owner, topic)
        grant = policy["grant"]
        if grant is None or not grant["active"]:
            raise AnswerError("grant_required")
        spec = grant["spec"]
        profile = verify_policy_profile(spec, self.runtime)
        kinds = data_kinds(bundle.payload)
        if not set(kinds).issubset(spec["allowed_data"]):
            raise AnswerError("grant_scope_denied")
        encoded = json.dumps(
            bundle.payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
        admission_task = asyncio.create_task(
            self._db(
                "admit",
                owner,
                topic,
                response_id,
                token,
                snapshot,
                bundle.context_revision,
                grant["version"],
                self.runtime.model_id,
                hashlib.sha256(encoded).hexdigest(),
                kinds,
                profile.context_tokens_bound,
                self.runtime.max_output_tokens,
            )
        )
        try:
            admission = await asyncio.shield(admission_task)
        except asyncio.CancelledError:
            try:
                admission = await self._settle(admission_task)
                await self._unknown(owner, admission)
            except Exception:
                pass
            raise
        if not admission["created"]:
            # Even an earlier committed intent whose transport never began is
            # not a licence to dispatch again. An explicit audit resolves it.
            raise AnswerError("provider_outcome_unknown")
        try:
            try:
                output = await self.runtime.generate(bundle.payload)
            except BaseException as exc:
                usage = getattr(exc, "usage", None)
                if usage is not None:
                    await self._account(owner, admission, usage)
                raise
            await self._account(owner, admission, output)
            # Account known usage before validating answer JSON/citations.
            # Invalid or revoked content must not erase a known usage receipt.
            return output
        except BaseException:
            await self._unknown(owner, admission)
            raise

    @staticmethod
    def _error_code(exc, dispatched):
        allowed = {
            "grant_required",
            "grant_expired",
            "grant_scope_denied",
            "grant_changed",
            "budget_exceeded",
            "account_frozen",
            "provider_profile_unverified",
            "provider_policy_mismatch",
            "authorization_changed",
            "authorization_denied",
            "response_ineligible",
        }
        if getattr(exc, "code", None) in allowed:
            return exc.code
        return GroundedChatService._error_code(exc, dispatched)
