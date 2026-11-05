"""Additional fix-specific checks; synthetic repository, actual service scheduling."""

import asyncio
import threading

import pytest
from test_chat_independent_core import Repo, Runtime, Search, ask
from vka_core.grounded_chat import GroundedChatService


def test_repeated_cancel_retains_slot_until_owned_begin_and_cleanup_settle():
    async def scenario():
        entered, release = threading.Event(), threading.Event()
        cleaning, release_cleanup = threading.Event(), threading.Event()

        class BlockingRepo(Repo):
            def begin(self, *args):
                result = super().begin(*args)
                entered.set()
                assert release.wait(4)
                return result

            def fail(self, *args):
                cleaning.set()
                assert release_cleanup.wait(4)
                return super().fail(*args)

        repo, model = BlockingRepo(), Runtime()
        service = GroundedChatService(repo, Search(), model)
        task = asyncio.create_task(ask(service))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not service._slot.acquire(blocking=False)
            release.set()
            assert await asyncio.to_thread(cleaning.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not service._slot.acquire(blocking=False)
            release_cleanup.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert repo.row["state"] == "failed"
            assert repo.row["error_code"] == "process_interrupted"
            assert not model.calls
            assert service._slot.acquire(blocking=False)
            service._slot.release()
        finally:
            release.set()
            release_cleanup.set()

    asyncio.run(scenario())


def test_cancelled_idempotent_begin_never_cleans_another_writers_response():
    async def scenario():
        entered, release = threading.Event(), threading.Event()

        class ExistingRepo(Repo):
            fail_count = 0

            def begin(self, *args):
                result = super().begin(*args)
                entered.set()
                assert release.wait(4)
                return result

            def fail(self, *args):
                self.fail_count += 1
                return super().fail(*args)

        repo, model = ExistingRepo(), Runtime()
        repo.row = {
            "response_id": "other-writer",
            "conversation_id": "conversation",
            "state": "running",
            "result": None,
            "error_code": None,
        }
        service = GroundedChatService(repo, Search(), model)
        task = asyncio.create_task(ask(service))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert repo.row["state"] == "running"
            assert repo.fail_count == 0
            assert not model.calls
        finally:
            release.set()

    asyncio.run(scenario())
