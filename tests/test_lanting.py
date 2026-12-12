from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.lanting import service


def fixture():
    core = FastAPI()
    core.state.settings = SimpleNamespace(
        api_owner_id="guild", api_chat_enabled=True, api_token=SecretStr("d" * 32)
    )
    core.state.chat_repository = Mock()
    core.state.chat_service = AsyncMock()
    core.state.chat_service.answer.side_effect = lambda owner, topic, cid, key, message: dict(
        topic_id=topic,
        conversation_id=cid,
        state="succeeded",
        result={"answer": "模拟回答", "private": "hidden"},
    )
    return core


class TestLanting(TestCase):
    def setUp(self):
        self.core = fixture()
        self.client = TestClient(service(self.core, "yanyun", "t" * 32))
        self.path = "/api/v1/chat"
        self.body = dict(
            request_id=str(uuid4()),
            conversation_id=str(uuid4()),
            user_id="a" * 64,
            message="怎么玩",
        )
        self.headers = {"Authorization": "Bearer " + "t" * 32}

    def send(self, **changes):
        return self.client.post(self.path, json={**self.body, **changes}, headers=self.headers)

    def test_access(self):
        for path in ["/docs", "/openapi.json", "/v1/topics"]:
            self.assertEqual(self.client.get(path).status_code, 404)
        with self.assertRaises(ValueError):
            service(self.core, "yanyun", "d" * 32)
        for headers in [{}, {"Authorization": "Bearer " + "d" * 32}]:
            self.assertEqual(
                self.client.post(self.path, json=self.body, headers=headers).status_code, 401
            )
        self.assertEqual(self.send(topic_id="other").status_code, 400)
        self.assertEqual(self.send(message=" " * 17000).status_code, 413)
        self.core.state.chat_repository.create_conversation.assert_not_called()

    def test_scope(self):
        answer = self.core.state.chat_service.answer
        result = self.send().json()
        self.assertEqual(set(result), {"request_id", "conversation_id", "answer", "status"})
        first = answer.call_args.args
        self.assertEqual(first[:2], ("guild", "yanyun"))
        self.send()
        self.assertEqual(first, answer.call_args.args)
        self.send(user_id="b" * 64)
        self.assertNotEqual(first[2], answer.call_args.args[2])
        self.send(conversation_id=str(uuid4()))
        self.assertNotEqual(first[2], answer.call_args.args[2])

    def test_fail_closed(self):
        answer = self.core.state.chat_service.answer
        answer.side_effect = None
        answer.return_value = {"topic_id": "other"}
        self.assertEqual(self.send().status_code, 503)
        answer.side_effect = RuntimeError("hidden")
        self.assertNotIn("hidden", self.send().text)

    def test_factory_isolates_memory(self):
        from unittest.mock import patch

        from vka_api.lanting import factory

        cfg = self.core.state.settings
        cfg.database_url = SecretStr("postgresql://fixture:fixture@127.0.0.1:5432/fixture")
        self.core.state.search_service = Mock()
        with (
            patch("vka_api.lanting.create_app", return_value=self.core),
            patch.dict("os.environ", LANTING_YANYUN_TOPIC_ID="yanyun", ZHIXU_CHAT_TOKEN="t" * 32),
        ):
            factory()
        repo = self.core.state.chat_service.repository
        self.assertFalse(repo.auto_research_enabled)
        for scope in ["", "yanyun"]:
            self.assertEqual(repo._memories(None, "guild", scope), [])
