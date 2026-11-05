"""Independent real-PG + real SearchService + actual SDK/MockTransport probes."""

import asyncio
import threading

import pytest
from test_grounded_chat_pg import runtime
from test_grounded_chat_pg import setup as setup
from vka_core.chat_contracts import AnswerError
from vka_core.grounded_chat import GroundedChatService


@pytest.mark.parametrize("mutation", ["forget", "cancel"])
def test_real_pg_revocation_during_preflight_blocks_dispatch(setup, mutation):
    repo, cid, search = setup
    repo.put_memory("owner", None, "synthetic", "synthetic-forgotten-memory", 0)
    calls = []
    entered, release = threading.Event(), threading.Event()
    original = search.resolve
    count = 0

    def paused(*args):
        nonlocal count
        count += 1
        result = original(*args)
        if count == 1:
            entered.set()
            assert release.wait(5)
        return result

    search.resolve = paused

    async def scenario():
        model = runtime(calls)
        task = asyncio.create_task(
            GroundedChatService(repo, search, model).answer(
                "owner", "topic", cid, "race", "项目资料存在哪里？"
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            if mutation == "forget":
                assert repo.delete_memory("owner", None, "synthetic", 1)
            else:
                response = repo.get_by_key("owner", "topic", cid, "race")
                assert repo.cancel("owner", "topic", response["response_id"])
            release.set()
            result = await task
            assert result["result"] is None
            assert result["state"] in ("failed", "cancelled")
            dispatched_count = len(calls)
            assert dispatched_count == 0, (
                "revocation committed before actual SDK transport was entered"
            )
        finally:
            release.set()
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await model.close()

    asyncio.run(scenario())


def test_real_pg_forget_during_old_key_revalidation_never_replays_answer(setup):
    repo, cid, search = setup
    repo.put_memory("owner", None, "synthetic", "synthetic-forgotten-memory", 0)
    calls = []
    entered, release = threading.Event(), threading.Event()

    async def scenario():
        model = runtime(calls)
        service = GroundedChatService(repo, search, model)
        try:
            first = await service.answer("owner", "topic", cid, "replay", "项目资料存在哪里？")
            assert first["state"] == "succeeded"
            original = search.resolve

            def paused(*args):
                result = original(*args)
                entered.set()
                assert release.wait(5)
                return result

            search.resolve = paused
            task = asyncio.create_task(
                service.answer("owner", "topic", cid, "replay", "项目资料存在哪里？")
            )
            assert await asyncio.to_thread(entered.wait, 5)
            assert repo.delete_memory("owner", None, "synthetic", 1)
            release.set()
            with pytest.raises(AnswerError, match="context_changed"):
                await task
            assert len(calls) == 1
        finally:
            release.set()
            await model.close()

    asyncio.run(scenario())


def test_real_pg_cancel_during_committed_begin_is_terminal(setup):
    repo, cid, search = setup
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    original = repo.begin

    def paused(*args):
        result = original(*args)  # Real transaction has committed before the event.
        entered.set()
        assert release.wait(5)
        completed.set()
        return result

    repo.begin = paused
    calls = []

    async def scenario():
        model = runtime(calls)
        task = asyncio.create_task(
            GroundedChatService(repo, search, model).answer(
                "owner", "topic", cid, "begin-race", "项目资料存在哪里？"
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            try:
                await task
            except asyncio.CancelledError:
                pass
            finally:
                release.set()
            assert await asyncio.to_thread(completed.wait, 5)
            row = repo.get_by_key("owner", "topic", cid, "begin-race")
            assert len(calls) == 0
            assert row["state"] == "failed", (
                "committed response remains running after coroutine cancellation"
            )
            assert row["error_code"] == "process_interrupted"
        finally:
            release.set()
            await model.close()

    asyncio.run(scenario())
