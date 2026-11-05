"""Independent deterministic probes; synthetic fixtures, no database or network."""

import asyncio
import copy
import json
import threading
from contextlib import contextmanager

import pytest
from vka_core.chat_contracts import AnswerError, build_prompt, validate_answer
from vka_core.chat_store import ChatRepository
from vka_core.grounded_chat import GroundedChatService

SNAP = {
    "generation_id": "11111111-1111-4111-8111-111111111111",
    "index_revision": 1,
    "data_revision": 1,
}
EV = {
    "chunk_id": "a" * 64,
    "source_id": "synthetic",
    "version_sha256": "b" * 64,
    "start": 0,
    "end": 8,
    "text": "资料存在本机数据库",
}
ANSWER = {
    "status": "answered",
    "answer": "资料存在本机数据库",
    "citations": [{"chunk_id": EV["chunk_id"], "quote": "本机数据库"}],
}


class Repo:
    def __init__(self):
        self.row = None
        self.revision = 0
        self.memories = [
            {
                "scope": "profile",
                "key": "synthetic",
                "value": "synthetic-forgotten-value",
                "version": 1,
            }
        ]

    def get_by_key(self, *args):
        return copy.deepcopy(self.row)

    def begin(self, *args):
        if self.row:
            return {"created": False, "response": copy.deepcopy(self.row)}
        self.row = {
            "response_id": "rid",
            "conversation_id": "conversation",
            "state": "running",
            "result": None,
            "error_code": None,
        }
        return {"created": True, "response": copy.deepcopy(self.row), "token": "synthetic-token"}

    def context(self, *args):
        return {
            "revision": self.revision,
            "snapshot": copy.deepcopy(SNAP),
            "messages": [],
            "memories": copy.deepcopy(self.memories),
        }

    def get_response(self, *args):
        return copy.deepcopy(self.row)

    def fail(self, owner, topic, rid, token, code):
        if self.row["state"] == "running":
            self.row.update(state="failed", error_code=code)
            return True
        return False

    def finish(self, owner, topic, rid, token, result, snap, revision):
        if self.row["state"] != "running" or revision != self.revision:
            return False
        self.row.update(state="succeeded", result=copy.deepcopy(result))
        return True


class Search:
    def __init__(self):
        self.before_resolve = None
        self.resolves = 0

    def search(self, *args):
        return {"snapshot": copy.deepcopy(SNAP), "evidence": [copy.deepcopy(EV)]}

    def resolve(self, *args):
        self.resolves += 1
        if self.resolves == 1 and self.before_resolve:
            self.before_resolve()
        return {"evidence": [copy.deepcopy(EV)], "missing_chunk_ids": []}


class Runtime:
    model_id = "synthetic-only"

    def __init__(self):
        self.calls = []
        self.action = None

    async def generate(self, payload):
        self.calls.append(copy.deepcopy(payload))
        if self.action:
            self.action()
        return {"text": json.dumps(ANSWER), "input_tokens": 1, "output_tokens": 1}


async def ask(service):
    return await service.answer("owner", "topic", "conversation", "key", "资料在哪？")


@pytest.mark.parametrize("mutation", ["forget", "cancel"])
def test_no_dispatch_if_revoked_during_preflight_resolve(mutation):
    """Pause actual orchestration at blocking resolve after its context/state checks."""

    async def scenario():
        repo, search, runtime = Repo(), Search(), Runtime()
        entered, release = threading.Event(), threading.Event()

        def block():
            entered.set()
            assert release.wait(3)

        search.before_resolve = block
        task = asyncio.create_task(ask(GroundedChatService(repo, search, runtime)))
        assert await asyncio.to_thread(entered.wait, 3)
        if mutation == "forget":
            repo.revision += 1
            repo.memories = []
        else:
            repo.row.update(state="cancelled", error_code="cancelled")
        release.set()
        result = await task
        assert result["result"] is None  # Publication is correctly blocked.
        assert len(runtime.calls) == 0, (
            "revocation completed before dispatch, yet runtime was called"
        )

    asyncio.run(scenario())


def test_cancel_during_begin_does_not_orphan_running_response():
    async def scenario():
        entered, release = threading.Event(), threading.Event()

        class SlowBegin(Repo):
            def begin(self, *args):
                result = super().begin(*args)
                entered.set()
                assert release.wait(3)
                return result

        repo, runtime = SlowBegin(), Runtime()
        service = GroundedChatService(repo, Search(), runtime)
        task = asyncio.create_task(ask(service))
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            release.set()
        await asyncio.sleep(0.02)
        assert not runtime.calls
        assert repo.row["state"] == "failed", (
            "begin committed but cancellation lost its response/token"
        )

    asyncio.run(scenario())


def test_unknown_same_key_never_redispatches():
    def unknown():
        raise RuntimeError("synthetic-sensitive-marker")

    repo, runtime = Repo(), Runtime()
    runtime.action = unknown
    service = GroundedChatService(repo, Search(), runtime)
    first = asyncio.run(ask(service))
    second = asyncio.run(ask(service))
    assert first == second
    assert first["error_code"] == "provider_outcome_unknown"
    assert len(runtime.calls) == 1
    assert "synthetic-sensitive-marker" not in json.dumps(first)


def test_forget_during_generation_blocks_publication():
    repo, runtime = Repo(), Runtime()
    runtime.action = lambda: setattr(repo, "revision", repo.revision + 1)
    result = asyncio.run(ask(GroundedChatService(repo, Search(), runtime)))
    assert result["state"] == "failed"
    assert result["error_code"] == "context_changed"
    assert result["result"] is None


@pytest.mark.parametrize(
    "change",
    [
        "unknown_id",
        "fabricated_quote",
        "provenance_override",
        "duplicate_quote",
        "quote_outside_prompt",
    ],
)
def test_forged_citation_rejected(change):
    evidence = {**EV, "text": "甲" * 1200 + "尾部证据", "end": 1204}
    bundle = build_prompt("问题", {"revision": 0, "messages": [], "memories": []}, [evidence])
    answer = copy.deepcopy(ANSWER)
    answer["citations"] = [{"chunk_id": EV["chunk_id"], "quote": "甲甲"}]
    row = answer["citations"][0]
    if change == "unknown_id":
        row["chunk_id"] = "unseen"
    if change == "fabricated_quote":
        row["quote"] = "伪造"
    if change == "provenance_override":
        row["source_id"] = "forged"
    if change == "duplicate_quote":
        answer["citations"].append(dict(row))
    if change == "quote_outside_prompt":
        row["quote"] = "尾部证据"
    with pytest.raises(AnswerError, match="invalid_model_answer"):
        validate_answer(json.dumps(answer), bundle)


def test_real_repository_context_memory_shape_consumable_by_prompt():
    """Execute real context(), substituting only SQL results; NOT a PostgreSQL test."""

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Conn:
        def execute(self, sql, args):
            if "memory_heads" in sql:
                return Rows(
                    [
                        {
                            "owner_id": "owner",
                            "scope_key": "",
                            "key": "synthetic",
                            "version": 1,
                            "value": "合成记忆",
                            "deleted": False,
                        }
                    ]
                    if args[1] == ""
                    else []
                )
            return Rows([])

    class ShapeRepo(ChatRepository):
        @contextmanager
        def _transaction(self):
            yield Conn()

        def _owner(self, conn, owner):
            return 1

        def _scope(self, conn, owner, topic):
            return {
                "active_generation_id": SNAP["generation_id"],
                "index_revision": 1,
                "data_revision": 1,
            }

        def _conversation(self, *args):
            return {}

    repo = ShapeRepo("postgresql://synthetic@localhost/synthetic")
    context = repo.context("owner", "topic", "11111111-1111-4111-8111-111111111111")
    bundle = build_prompt("问题", context, [EV])
    assert bundle.payload["memories"][0]["scope"] == "profile"
