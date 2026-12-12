import json

import pytest
from vka_api.guild_intent import ReviewedAnswer, classify, faq_key, followup_query, normalize, plan
from vka_core.chat_contracts import AnswerError, build_prompt, validate_answer


def test_social_requires_complete_match():
    for s in ("你好！", "你是谁？", "你好，你叫什么名字呀？", "多谢", "hello", "再见"):
        assert classify(s).reply
    for s in (
        "你好，心力怎么花？",
        "你是谁的师父？",
        "谢谢，另外问下升级",
        "你好！那今天啥价格？",
        "hi，我想问调律",
    ):
        assert not classify(s).reply


def test_natural_short_questions():
    for s in ("请问一下，用体力做哪种菜比较好呀？", "体力现在做什么菜合适啊？"):
        assert faq_key(s) == "体力做什么菜"
    assert faq_key("换了新装备后之前的叠音还在吗？") == "换装备叠音会掉吗"
    assert faq_key("新手如何挣点宝钱？") == "宝钱怎么获得"
    assert faq_key("易水歌在哪儿买？") == "易水歌在哪买"


def test_fall_through_for_uncertainty():
    for s in (
        "给我列最新的每周必买清单",
        "宝钱有什么用，怎么赚？",
        "体力做什么菜最贵",
        "我不想赚宝钱",
        "那之前的呢？",
        "为什么你说宝钱可以交易？",
        "双刀毕业怎么配",
        "心力做什么菜",
    ):
        assert faq_key(s) is None
    assert classify("今天我们服的市价").kind == "timely"
    assert classify("体力").kind != classify("心力").kind


def test_followup():
    assert (
        followup_query("那调律呢？", "换装备会掉叠音吗？") == "换装备会掉叠音吗？\n追问：那调律呢？"
    )
    assert followup_query("那调律呢？", "") == "那调律呢？"
    assert followup_query("宝钱怎么赚？", "练双刀") == "宝钱怎么赚？"


def test_scoped_retrieval_and_pending_context():
    item = ReviewedAnswer("guide", "a" * 64, "原文。", "说明。", 0)
    catalog = {"宝钱怎么获得": item, "换装后调律会继承吗": item}
    assert plan("你是谁？", "装备", catalog).query == ""
    route = plan("怎么获得宝钱？", "武学怎么学？", catalog)
    assert route.query == "怎么获得宝钱？" and route.candidate == item
    assert plan("那怎么获得？", "宝钱是什么？", catalog).query.startswith("宝钱是什么？")
    assert plan("那调律呢？", "叠音换装备会掉吗？", catalog).candidate == item
    for previous in ("", "宝钱是什么？", "叠音和调律都是什么？"):
        assert plan("那调律呢？", previous, catalog).candidate is None
    assert len(plan("那怎么获得？", "长" * 2000, catalog).query) < 256
    assert len(plan("长" * 2000, "", catalog).query) == 256
    for invalid in ("你好\x00", "\t\t", "长" * 2001):
        with pytest.raises(AnswerError):
            plan(invalid, "", catalog)


def test_no_shortcut_for_dynamic_or_combined_questions_even_with_catalog_entry():
    item = ReviewedAnswer("guide", "a" * 64, "原文。", "说明。", 0)
    for question in (
        "当前价格",
        "那现在多少钱",
        "这个服的市价",
        "这个怎么弄",
        "宝钱怎么赚，怎么用？",
        "如何获得宝钱？另外体力怎么用？",
        "今天买什么最省钱",
        "宝钱怎么赚？叠音呢？",
    ):
        route = plan(question, "买易水歌", {normalize(question): item})
        assert route.query and not route.intent.reply and route.candidate is None
    assert plan("那现在多少钱", "买易水歌", {}).query.startswith("买易水歌")


def test_only_current_verbatim_evidence_can_support_reviewed_answer():
    candidate = ReviewedAnswer("guide", "a" * 64, "验证内容。", "已核实。", 32)
    row = dict(
        chunk_id="b" * 64,
        source_id="guide",
        version_sha256="a" * 64,
        text="标题。验证内容。",
        start=29,
        end=37,
    )
    assert candidate.match([]) is None
    for change in (
        dict(source_id="other"),
        dict(version_sha256="f" * 64),
        dict(text="验证内"),
        dict(chunk_id=""),
    ):
        assert candidate.match([{**row, **change}]) is None
    bundle = build_prompt("如何获得宝钱？", {"revision": 1, "messages": [], "memories": []}, [row])
    answer = candidate.match(bundle.payload["evidence"])
    validated = validate_answer(json.dumps(answer), bundle)
    assert validated["citations"][0]["start"] == 32
    assert validated["citations"][0]["version_sha256"] == candidate.version_sha256


def test_disambiguation_and_word_boundaries():
    candidate = ReviewedAnswer("guide", "a" * 64, "可以交易。", "允许交易。", 7)
    for question in (
        "今天有什么活动？",
        "体力现在做什么菜最赚钱？",
        "蹊跷找谁交？",
        "宝钱怎么赚，心力怎么花？",
    ):
        assert (
            plan(question, "开封的蹊跷怎么收集？", {normalize(question): candidate}).candidate
            is None
        )
    assert faq_key("宝钱能干嘛？") == "宝钱有什么用"
    assert plan("那宝钱怎么赚？", "双刀怎么配？", {}).query == "那宝钱怎么赚？"
    assert plan("现在多少钱？", "易水歌在哪买？", {}).query.startswith("易水歌")
    evidence = dict(source_id="guide", version_sha256="a" * 64, chunk_id="b" * 64, start=0)
    assert candidate.match([{**evidence, "text": "绑定的道具不可以交易。"}]) is None
    assert candidate.match([{**evidence, "text": "新手。可以交易。"}]) is None


def test_wrapped_negation_and_market_comparisons_never_shortcut():
    value = ReviewedAnswer("guide", "a" * 64, "可以交易。", "仅供测试。", 7)
    evidence = dict(source_id="guide", version_sha256="a" * 64, chunk_id="b" * 64, start=0)
    assert value.match([{**evidence, "text": "绑定的道具不\n可以交易。"}]) is None
    assert value.match([{**evidence, "text": "## 能卖？\n可以交易。"}])
    for q in (
        "体力做什么菜最卖钱？",
        "用体力做什么菜比较卖钱？",
        "交易行目前报价多少",
        "宝钱怎么赚及怎么用",
        "体力现在做什么菜比较好卖？",
        "体力做什么菜比较赚钱？",
        "宝钱怎么赚和怎么花？",
    ):
        assert plan(q, "", {normalize(q): value, "体力做什么菜": value}).candidate is None
