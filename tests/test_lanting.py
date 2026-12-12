from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.lanting import service
from vka_core.agent_runtime import AgentRuntime


def fixture():
    core = FastAPI()
    core.state.settings = SimpleNamespace(
        api_owner_id="guild", api_chat_enabled=True, api_token=SecretStr("d" * 32)
    )
    core.state.chat_repository = Mock()
    core.state.chat_service = AsyncMock()
    core.state.chat_service.runtime = None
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
        cfg.text_model_id = "deepseek-flash"
        runtime = AgentRuntime(
            model_id=cfg.text_model_id, base_url="https://api.deepseek.com", api_key="fixture"
        )
        self.core.state.search_service = Mock()
        with (
            patch("vka_api.lanting.create_app", return_value=self.core),
            patch.dict("os.environ", LANTING_YANYUN_TOPIC_ID="yanyun", ZHIXU_CHAT_TOKEN="t" * 32),
        ):
            with self.assertRaises(ValueError):
                factory()
            self.core.state.chat_service.runtime = runtime
            factory()
        self.assertIs(self.core.state.chat_service.runtime, runtime)
        self.assertIs(self.core.state.chat_service.search, self.core.state.search_service)
        self.assertIn("个别演示不能代表全服", runtime._instructions)
        repo = self.core.state.chat_service.repository
        self.assertFalse(repo.auto_research_enabled)
        for scope in ["", "yanyun"]:
            self.assertEqual(repo._memories(None, "guild", scope), [])

    def test_guild_answer(self):
        from vka_api.lanting import guild_answer
        from vka_core.chat_contracts import display_answer_text

        base = AgentRuntime._instructions
        runtime = AgentRuntime(
            model_id="deepseek-flash", base_url="https://api.deepseek.com", api_key="fixture"
        )
        self.core.state.chat_service.runtime = runtime
        service(self.core, "yanyun", "t" * 32)
        self.assertEqual(AgentRuntime._instructions, base)
        self.assertIn("直接回答最新一句", runtime._instructions)
        self.assertTrue(runtime._instructions.startswith(base))
        text = "先看商店。" + "需要材料时再换。" * 9
        result = {"status": "answered", "answer": text}
        shown = guild_answer(result)
        self.assertIn("。\n\n", shown)
        self.assertEqual(shown.replace("\n", ""), text)
        result.update(status="partially_answered", unanswered_questions=["怎么换？"])
        self.assertEqual(guild_answer(result), display_answer_text(result))
        self.assertNotIn("模型", guild_answer({"status": "insufficient_evidence"}))

    def test_reviewed_diagrams_only_with_a_supporting_quote(self):
        cases = [
            (
                "gear-slots",
                "左四和右四怎么分？",
                "左四和右四看装备部位。",
                "主副武器、环、佩通常合称左四件。头盔、胸甲、胫甲、腕甲为右四件。",
            ),
            (
                "pawn-flow",
                "药品怎么卖？",
                "到销金窟典当换宝钱。",
                "卖药、食物等可收购的消耗品，在销金窟点「典当」换宝钱。",
            ),
            (
                "sale-prices",
                "菜价在哪看？",
                "在交易的出售道具里看收购价。",
                "进「交易」选「出售道具」，点一种菜，先看销金窟朝奉的单价，再点下方的收购方。",
            ),
        ]
        for diagram, question, answer, quote in cases:
            with self.subTest(diagram=diagram):
                result = {"status": "answered", "answer": answer, "citations": [{"quote": quote}]}
                self.core.state.chat_service.answer.side_effect = lambda o, t, c, k, m: dict(
                    topic_id=t, conversation_id=c, state="succeeded", result=result
                )
                response = self.send(message=question).json()
                self.assertEqual(response["diagram"], diagram)
                self.assertEqual(response["diagram_scope"], "reference")
                self.assertNotIn("citations", response)
                for opt_out in ("只要文字", "不要配图", "请别发图片", "只看文字", "纯文本"):
                    self.assertNotIn("diagram", self.send(message=question + opt_out).json())

                def check_reference(scope):
                    shown = self.send(message=question).json()
                    self.assertEqual(shown["diagram"], diagram)
                    self.assertEqual(shown["diagram_scope"], scope)

                result["citations"] = [{"quote": quote + "该攻略已过时，现版本待确认。"}]
                check_reference("historical")
                result["citations"] = [{"quote": quote + "现版本待确认。"}]
                check_reference("unverified")
                result["citations"] = [{"quote": "资料曾写道『" + quote + "』这条已废止。"}]
                check_reference("historical")
                result["citations"] = [{"quote": quote}, {"quote": "本赛季已移除该功能。"}]
                check_reference("historical")
                result["citations"] = [{"quote": quote}]
                result["answer"] = answer + "现在换不了了。"
                check_reference("historical")
                result["answer"] = "【版本待核实】" + answer
                check_reference("unverified")
                result.update(
                    status="partially_answered", answer=answer, unanswered_questions=["何时？"]
                )
                check_reference("unverified")
                result.update(
                    status="conflicting_evidence", citations=[{"quote": quote}, {"quote": "有分歧"}]
                )
                check_reference("conflict")
                result["status"] = "answered"
                result["citations"] = [{"quote": "外部图片 https://example.invalid/"}]
                result["diagram"] = "gear-slots"
                self.assertNotIn("diagram", self.send(message=question).json())
                result.update(status="insufficient_evidence", citations=[])
                self.assertNotIn("diagram", self.send(message=question).json())
