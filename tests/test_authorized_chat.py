"""Gateway scheduling and cost semantics; synthetic ledger and explicit runtime."""

import asyncio
import json
import threading

import pytest
from test_chat_independent_core import Repo, Runtime, Search, ask
from vka_core.authorized_chat import AuthorizedChatService, data_kinds
from vka_core.provider_profiles import provider_profile


def spec():
    return {
        "provider": "deepseek",
        "model_id": "deepseek-flash",
        "endpoint": "https://api.deepseek.com",
        "price_version": "deepseek-usd-2026-11-05-peak",
        "input_price_microusd_per_million": 300_000,
        "output_price_microusd_per_million": 1_200_000,
        "input_token_limit": 1_048_576,
        "output_token_limit": 1024,
        "allowed_data": ["question", "evidence", "history", "profile_memory", "topic_memory"],
    }


class Model(Runtime):
    model_id = "deepseek-flash"
    max_output_tokens = 1024


class Ledger(Repo):
    def __init__(self):
        super().__init__()
        self.grant = {"version": 1, "active": True, "spec": spec()}
        self.admissions = []
        self.settlements = []
        self.unknown = []
        self.operation_state = None
        self.admission_created = True

    def summary(self, *args):
        return {"grant": self.grant}

    def admit(self, *args):
        self.admissions.append(args)
        self.operation_state = "dispatching"
        return {
            "created": self.admission_created,
            "operation": {"operation_id": "operation"},
            "dispatch_token": "private-operation-token",
        }

    def settle(self, *args):
        self.settlements.append(args)
        self.operation_state = "settled"
        return {"state": "settled"}

    def mark_unknown(self, *args):
        self.unknown.append(args)
        if self.operation_state == "dispatching":
            self.operation_state = "unknown"


def test_durable_admission_precedes_wire_and_known_usage_is_settled():
    repo, model = Ledger(), Model()

    def on_call():
        assert repo.operation_state == "dispatching"
        assert len(repo.admissions) == 1
        assert not repo.settlements

    model.action = on_call
    service = AuthorizedChatService(repo, Search(), model)
    result = asyncio.run(ask(service))
    assert result["state"] == "succeeded"
    assert repo.operation_state == "settled"
    assert repo.admissions[0][-2:] == (1_048_576, 1024)
    assert repo.admissions[0][-3] == ["evidence", "profile_memory", "question"]
    assert len(repo.admissions[0][-4]) == 64
    assert len(repo.settlements) == 1
    assert "private-operation-token" not in json.dumps(result)
    assert asyncio.run(ask(service)) == result
    assert len(model.calls) == 1


@pytest.mark.parametrize(
    "change,code",
    [
        ("missing", "grant_required"),
        ("revoked", "grant_required"),
        ("scope", "grant_scope_denied"),
        ("price", "provider_policy_mismatch"),
        ("version", "provider_policy_mismatch"),
        ("input_bound", "provider_policy_mismatch"),
        ("output_bound", "provider_policy_mismatch"),
        ("model", "provider_policy_mismatch"),
    ],
)
def test_policy_denial_neither_reserves_nor_calls(change, code):
    repo, model = Ledger(), Model()
    if change == "missing":
        repo.grant = None
    elif change == "revoked":
        repo.grant["active"] = False
    elif change == "scope":
        repo.grant["spec"]["allowed_data"] = ["question", "evidence"]
    else:
        key, value = {
            "price": ("input_price_microusd_per_million", 1),
            "version": ("price_version", "other"),
            "input_bound": ("input_token_limit", 100),
            "output_bound": ("output_token_limit", 10),
            "model": ("model_id", "other"),
        }[change]
        repo.grant["spec"][key] = value
    response = asyncio.run(ask(AuthorizedChatService(repo, Search(), model)))
    assert response["error_code"] == code
    assert not model.calls and not repo.admissions and not repo.settlements


def test_committed_old_admission_is_not_dispatched_again():
    repo, model = Ledger(), Model()
    repo.admission_created = False
    result = asyncio.run(ask(AuthorizedChatService(repo, Search(), model)))
    assert result["error_code"] == "provider_outcome_unknown"
    assert not model.calls and not repo.unknown


def test_invalid_answer_still_accounts_known_usage():
    class InvalidAnswer(Model):
        async def generate(self, payload):
            return {"text": "not JSON", "input_tokens": 31, "output_tokens": 4}

    repo = Ledger()
    result = asyncio.run(ask(AuthorizedChatService(repo, Search(), InvalidAnswer())))
    assert result["error_code"] == "invalid_model_answer"
    assert repo.operation_state == "settled"
    assert repo.settlements[0][3:5] == (31, 4)
    assert not repo.unknown


@pytest.mark.parametrize("where", ["transport", "usage", "settlement"])
def test_unknown_cost_never_becomes_zero_or_a_second_call(where):
    class FailingModel(Model):
        async def generate(self, payload):
            if where == "transport":
                self.calls.append(payload)
                raise RuntimeError("synthetic-private-message")
            result = await super().generate(payload)
            if where == "usage":
                result["input_tokens"] = True
            return result

    class FailingLedger(Ledger):
        def settle(self, *args):
            if where == "settlement":
                raise RuntimeError("synthetic-dsn")
            return super().settle(*args)

    repo, model = FailingLedger(), FailingModel()
    service = AuthorizedChatService(repo, Search(), model)
    first = asyncio.run(ask(service))
    assert first["state"] == "failed"
    assert repo.operation_state == "unknown"
    assert asyncio.run(ask(service)) == first
    assert len(model.calls) == 1
    assert "synthetic-private-message" not in json.dumps(first)


def test_cancel_while_admission_commit_returns_preserves_unknown_without_dispatch():
    async def scenario():
        entered, release = threading.Event(), threading.Event()

        class SlowAdmit(Ledger):
            def admit(self, *args):
                result = super().admit(*args)
                entered.set()
                assert release.wait(4)
                return result

        repo, model = SlowAdmit(), Model()
        service = AuthorizedChatService(repo, Search(), model)
        task = asyncio.create_task(ask(service))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not service._slot.acquire(blocking=False)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert repo.operation_state == "unknown"
            assert not model.calls
            assert repo.row["state"] == "failed"
        finally:
            release.set()

    asyncio.run(scenario())


def test_all_data_categories_are_explicit_and_unverified_model_has_no_fallback():
    assert data_kinds(
        {"history": [{}], "memories": [{"scope": "topic"}, {"scope": "profile"}]}
    ) == ["evidence", "history", "profile_memory", "question", "topic_memory"]
    with pytest.raises(Exception, match="provider_profile_unverified"):
        provider_profile("unknown-provider-model")


@pytest.mark.parametrize("phase", ["settle", "finish", "fail"])
def test_repeated_cancel_owns_all_mutating_threads_until_completion(phase):
    async def scenario():
        entered, release = threading.Event(), threading.Event()

        class BlockingLedger(Ledger):
            def settle(self, *args):
                if phase == "settle":
                    entered.set()
                    assert release.wait(4)
                return super().settle(*args)

            def finish(self, *args):
                if phase == "finish":
                    entered.set()
                    assert release.wait(4)
                return super().finish(*args)

            def fail(self, *args):
                if phase == "fail":
                    entered.set()
                    assert release.wait(4)
                return super().fail(*args)

        class Output(Model):
            async def generate(self, payload):
                result = await super().generate(payload)
                if phase == "fail":
                    result["text"] = "not JSON"
                return result

        repo, model = BlockingLedger(), Output()
        service = AuthorizedChatService(repo, Search(), model)
        task = asyncio.create_task(ask(service))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            for _ in range(3):
                task.cancel()
                await asyncio.sleep(0.01)
                assert not task.done()
                assert not service._slot.acquire(blocking=False)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert service._slot.acquire(blocking=False)
            service._slot.release()
            assert repo.row["state"] != "running"
            assert repo.operation_state == "settled" and len(repo.settlements) == 1
            assert len(model.calls) == 1
        finally:
            release.set()

    asyncio.run(scenario())
