"""Observable short-followup behavior; history scope is separately tested with real PG."""

import pytest
from vka_core.chat_contracts import retrieval_query

PREVIOUS = "青岚资料室的扫描申请能选择哪种电子副本交付格式？"
HISTORY = [{"role": "user", "text": PREVIOUS}]


@pytest.mark.parametrize(
    "question",
    [
        "那这份电子副本会保留多久，逾期怎样处理？",
        "那份资料的来源呢？",
        "这些内容有什么共同点？",
        "那些规定是否冲突？",
        "这段文字出自哪里？",
        "那段文字如何理解？",
        "这条规则何时生效？",
        "那条规则适用什么情况？",
        "这项要求如何执行？",
        "那项要求还有例外吗？",
    ],
)
def test_demonstrative_followups_use_recent_user_question(question):
    assert retrieval_query(question, HISTORY) == PREVIOUS + "\n追问：" + question


def test_query_uses_latest_user_only_not_assistant_or_older_question():
    messages = [
        {"role": "user", "text": "旧主题的问法"},
        {"role": "assistant", "text": "助手的虚构推断"},
        *HISTORY,
        {"role": "assistant", "text": "另一个助手的推断"},
    ]
    query = retrieval_query("这些内容如何保存？", messages)
    assert query == PREVIOUS + "\n追问：这些内容如何保存？"
    assert "助手" not in query and "旧主题" not in query


@pytest.mark.parametrize("history", [[], [{"role": "assistant", "text": PREVIOUS}]])
def test_missing_valid_user_context_does_not_invent_antecedent(history):
    assert retrieval_query("这份副本保留多久？", history) == "这份副本保留多久？"


def test_independent_question_and_identical_previous_are_not_expanded():
    assert retrieval_query("Redis如何保存缓存？", HISTORY) == "Redis如何保存缓存？"
    question = "这份副本保留多久？"
    assert retrieval_query(question, [{"role": "user", "text": question}]) == question


def test_short_question_boundary_and_long_previous_are_bounded_without_losing_current():
    short = "这些" + "字" * 46
    long = short + "字"
    history = [{"role": "user", "text": "旧" * 2000}]
    assert retrieval_query(short, history) == "旧" * 160 + "\n追问：" + short
    assert retrieval_query(long, history) == long
    assert len(retrieval_query(short, history)) <= 256
    assert retrieval_query("新" * 2000, history) == "新" * 256


def test_current_question_normalized_before_followup_detection():
    question = "  这份 e\u0301 副本\r\n保留多久？  "
    assert retrieval_query(question, HISTORY) == PREVIOUS + "\n追问：这份 é 副本\n保留多久？"


@pytest.mark.parametrize("q", ["他们怎么选？", "那最近她们呢？", "现在，他们一般去哪儿？"])
def test_plural_subject_needs_a_valid_recent_user_turn(q):
    assert retrieval_query(q, HISTORY) == PREVIOUS + "\n追问：" + q
    assert retrieval_query(q, [{"role": "assistant", "text": PREVIOUS}]) == q
    assert retrieval_query(q, [{"role": "user", "text": q}]) == q
    assert retrieval_query(q + "字" * 48, HISTORY) == q + "字" * 48
    independent = "新玩家怎么邀请他们？"
    assert retrieval_query(independent, HISTORY) == independent
