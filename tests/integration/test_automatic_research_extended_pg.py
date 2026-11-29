"""DEV-023 causal tests on owned disposable PG; no network or model calls."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from vka_core.authorized_chat import AuthorizedChatRepository
from vka_core.chat_contracts import (
    INSUFFICIENT_ANSWERS,
    assess_evidence,
    build_prompt,
    validate_answer,
)
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.privacy import PrivacyRepository
from vka_core.queue import QueueRepository
from vka_core.research import ResearchRepository
from vka_core.source_extract import extract_source
from vka_core.vector_store import TopicPurged

OWNER, TOPIC = "owner", "topic"
URL = "https://example.org/a"


def sql(dsn, query, params=()):
    with psycopg.connect(dsn) as conn:
        return conn.execute(query, params).fetchall()


def configure(repo, owner=OWNER, topic=TOPIC, revision=0, **changes):
    spec = dict(
        enabled=True,
        urls=[URL],
        max_runs=5,
        per_run_request_limit=2,
        total_request_limit=4,
        run_seconds=120,
        ttl_seconds=600,
    )
    spec.update(changes)
    return repo.set_research_policy(owner, topic, revision, **spec)


@pytest.fixture
def env(pg_dsn):
    privacy = PrivacyRepository(pg_dsn)
    privacy.migrate()
    research = ResearchRepository(pg_dsn)
    chat = AuthorizedChatRepository(pg_dsn)
    chat.auto_research_enabled = True
    for owner, topic in ((OWNER, TOPIC), (OWNER, "other"), ("other", TOPIC)):
        privacy.create_topic(owner, topic, "合成主题")
        research.set_policy(
            owner, topic, mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
        )
        configure(research, owner, topic)
    return pg_dsn, privacy, research, chat


def begin(chat, question, owner=OWNER, topic=TOPIC):
    conversation = str(uuid4())
    chat.create_conversation(owner, topic, conversation, "合成会话")
    started = chat.begin(owner, topic, conversation, "key", question, str(uuid4()))
    return started, chat.context(owner, topic, conversation)["revision"]


def finish(chat, started, revision, owner=OWNER, topic=TOPIC):
    result = dict(
        status="insufficient_evidence",
        answer=INSUFFICIENT_ANSWERS["no_candidates"],
        citations=[],
        snapshot=None,
        context_revision=revision,
        context_limited=False,
        usage={"input_tokens": 0, "output_tokens": 0},
        model_id=None,
        evidence_assessment={"outcome": "no_candidates", "provided_count": 0},
    )
    return chat.finish(
        owner, topic, started["response"]["response_id"], started["token"], result, None, revision
    )


def ask(env, question, owner=OWNER, topic=TOPIC):
    _, _, research, chat = env
    started, revision = begin(chat, question, owner, topic)
    assert finish(chat, started, revision, owner, topic)
    rid = started["response"]["response_id"]
    return started, revision, research.response_run(owner, topic, rid)["run"]


def ask_no_candidates_with_context(env, question):
    _, _, research, chat = env
    started, revision = begin(chat, question)
    context = chat.context(OWNER, TOPIC, started["response"]["conversation_id"])
    result = assess_evidence(dict(status="insufficient_evidence", citations=[]), 0)
    result.update(
        snapshot=context["snapshot"],
        context_revision=context["revision"],
        context_limited=False,
        model_id=None,
        usage={"input_tokens": 0, "output_tokens": 0},
    )
    assert chat.finish(
        OWNER,
        TOPIC,
        started["response"]["response_id"],
        started["token"],
        result,
        context["snapshot"],
        context["revision"],
    )
    rid = started["response"]["response_id"]
    return started, research.response_run(OWNER, TOPIC, rid)["run"]


def test_automatic_research_extended_pg_duplicate_response_and_question(env):
    dsn, _, research, chat = env
    started, revision, first = ask(env, "相同  问题")
    assert first["decision"] == "queued"
    assert not finish(chat, started, revision)
    _, _, second = ask(env, "相同 问题")
    assert second["reason"] == "duplicate_question" and second["collection"] is None
    assert research.response_run(OWNER, TOPIC, started["response"]["response_id"])["run"] == first
    assert sql(
        dsn,
        "SELECT count(*),count(task_id) FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s",
        (OWNER, TOPIC),
    ) == [(2, 1)]
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (1, 2)


def test_automatic_research_extended_pg_concurrent_same_question(env):
    dsn, _, research, chat = env
    pairs = [begin(chat, "并发相同问题") for _ in range(2)]
    gate = Barrier(2)

    def worker(pair):
        gate.wait(timeout=10)
        started, revision = pair
        assert finish(chat, started, revision)
        return research.response_run(OWNER, TOPIC, started["response"]["response_id"])["run"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = list(pool.map(worker, pairs))
    assert sorted(r["decision"] for r in runs) == ["queued", "stopped"]
    assert [r["reason"] for r in runs if r["decision"] == "stopped"] == ["duplicate_question"]
    assert sql(
        dsn,
        "SELECT count(*),count(task_id) FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s",
        (OWNER, TOPIC),
    ) == [(2, 1)]
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (1, 2)


def test_automatic_research_extended_pg_concurrent_budget_and_question(env):
    _, _, research, chat = env
    pairs = [begin(chat, question) for question in ("相同问题", "相同问题", "另一问题", "第三问题")]
    gate = Barrier(len(pairs))

    def worker(pair):
        gate.wait(timeout=10)
        started, revision = pair
        assert finish(chat, started, revision)
        return research.response_run(OWNER, TOPIC, started["response"]["response_id"])["run"]

    with ThreadPoolExecutor(max_workers=len(pairs)) as pool:
        runs = list(pool.map(worker, pairs))
    assert sum(r["decision"] == "queued" for r in runs) == 2
    assert all(r["reason"] in (None, "duplicate_question", "budget_exhausted") for r in runs)
    same = runs[:2]
    assert sum(r["decision"] == "queued" for r in same) <= 1
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (2, 4)


def test_automatic_research_extended_pg_reconfigure_cancels_only_bound_child(env):
    dsn, _, research, _ = env
    _, _, run = ask(env, "自动索引")
    parent_id = run["collection"]["task_id"]
    parent = research.claim_source("auto-collector")
    assert str(parent["id"]) == parent_id
    research.admit_request(parent["id"], parent["lease_token"], URL)
    raw = b"synthetic auto source"
    research.store_result(
        parent["id"],
        parent["lease_token"],
        "web-" + hashlib.sha256(URL.encode()).hexdigest(),
        raw,
        extract_source(raw, "text/plain"),
        original_uri=URL,
        resolved_uri=URL,
        fetched_at=datetime.now(UTC).isoformat(),
    )
    prepared = research.prepare_index(parent["id"], parent["lease_token"])
    child_id = prepared["index"]["task_id"]
    imports = ImportRepository(dsn)
    child = imports.claim_import("auto-indexer")
    assert str(child["id"]) == child_id
    docs = imports.payload(child["id"], child["lease_token"])["documents"]
    vectors = [[1.0] + [0.0] * 1023 for doc in docs for _ in doc["chunks"]]
    manual = research.submit_supplement(
        OWNER,
        TOPIC,
        [URL],
        "manual",
        question="手动问题",
        gap_kind="missing_evidence",
        request_limit=2,
        run_seconds=120,
    )
    configure(research, revision=1)
    auto = research.response_run(OWNER, TOPIC, run["response_id"])["run"]["collection"]
    assert auto["state"] == "cancelled" or auto["index"]["state"] == "cancelled"
    assert research.get_source(OWNER, TOPIC, manual["task_id"])["state"] == "queued"
    assert sql(dsn, "SELECT state FROM vka_queue.tasks WHERE id=%s", (child_id,)) == [
        ("cancelled",)
    ]
    with pytest.raises(ImportJobError):
        imports.publish(child["id"], child["lease_token"], vectors)


def test_automatic_research_extended_pg_expiry_caps_queued_deadline(env):
    dsn, _, research, _ = env
    configure(research, revision=1, ttl_seconds=30, run_seconds=120)
    _, _, run = ask(env, "期限问题")
    task = run["collection"]["task_id"]
    deadline, expires = sql(
        dsn,
        "SELECT t.deadline_at,p.expires_at FROM vka_queue.tasks t "
        "JOIN vka_research.policies p ON p.owner_id=%s AND p.scope_id=%s WHERE t.id=%s",
        (OWNER, TOPIC, task),
    )[0]
    assert deadline == expires
    sql(
        dsn,
        "UPDATE vka_queue.tasks SET deadline_at=clock_timestamp()-interval '1 second' "
        "WHERE id=%s RETURNING id",
        (task,),
    )
    sql(
        dsn,
        "UPDATE vka_research.policies SET expires_at=clock_timestamp()-interval '1 second' "
        "WHERE owner_id=%s AND scope_id=%s RETURNING revision",
        (OWNER, TOPIC),
    )
    assert research.claim_source("late") is None
    _, _, stopped = ask(env, "期限后另一个问题")
    assert stopped["reason"] == "policy_expired" and stopped["collection"] is None
    assert research.get_research_policy(OWNER, TOPIC)["started_runs"] == 1


def test_automatic_research_extended_pg_owner_scope_isolation_and_purge(env):
    dsn, privacy, research, chat = env
    started, revision, first = ask(env, "相同私有问题")
    for owner, topic in ((OWNER, "other"), ("other", TOPIC)):
        assert research.response_run(owner, topic, first["response_id"])["run"] is None
        _, _, other = ask(env, "相同私有问题", owner, topic)
        assert other["decision"] == "queued"
        assert other["collection"]["task_id"] != first["collection"]["task_id"]
    late, late_revision = begin(chat, "等待清除的私有问题")
    preview = privacy.preview(OWNER, TOPIC)
    privacy.purge(OWNER, TOPIC, str(uuid4()), preview["confirmation_sha256"], TOPIC, True)
    for table in ("vka_research.runs", "vka_research.policies"):
        assert sql(
            dsn, f"SELECT count(*) FROM {table} WHERE owner_id=%s AND scope_id=%s", (OWNER, TOPIC)
        ) == [(0,)]
        assert sql(dsn, f"SELECT count(*) FROM {table}") == [(2,)]
    assert sql(
        dsn, "SELECT count(*) FROM vka_queue.tasks WHERE id=%s", (first["collection"]["task_id"],)
    ) == [(0,)]
    assert sql(
        dsn,
        "SELECT question,state FROM vka_chat.responses WHERE response_id=%s",
        (started["response"]["response_id"],),
    ) == [("", "succeeded")]
    with pytest.raises(TopicPurged):
        finish(chat, late, late_revision)
    assert sql(
        dsn,
        "SELECT count(*) FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s",
        (OWNER, TOPIC),
    ) == [(0,)]
    with pytest.raises(TopicPurged):
        configure(research, revision=0)


@pytest.fixture
def partial_args(env):
    from test_billing_pg import admit, settle
    from test_billing_pg import configure as grant_model
    from test_chat_store_pg import activate
    from vka_core.index_lifecycle import IndexRepository

    dsn, _, _, chat = env
    index = IndexRepository(dsn)
    snapshot = activate((chat, index, None, dsn), text="资料室接受到访。")
    # Real indexed synthetic evidence and accounting, without any provider or encoder.
    lease = index.acquire(OWNER, TOPIC, "chat-p")
    try:
        token = lease["lease_token"]
        hit = index.search_leased(OWNER, TOPIC, token, "chat-p", [1.0] + [0.0] * 1023, k=1)[0]
        evidence = index.resolve_leased(OWNER, TOPIC, token, "chat-p", [hit["chunk_id"]])
    finally:
        index.release(OWNER, TOPIC, lease["lease_token"])
    grant_model(chat)

    def prepare(question, gaps):
        started, revision = begin(chat, question)
        admitted = admit(chat, started, snapshot=snapshot, data_kinds=["question", "evidence"])
        settle(chat, admitted, key=str(uuid4()))
        bundle = build_prompt(question, {"revision": revision}, evidence)
        quote = evidence[0]["text"]
        result = validate_answer(
            json.dumps(
                {
                    "status": "partially_answered",
                    "answer": quote,
                    "citations": [{"chunk_id": hit["chunk_id"], "quote": quote}],
                    "unanswered_questions": gaps,
                }
            ),
            bundle,
        )
        result = assess_evidence(result, 1, evidence=evidence, question=question)
        result.update(
            snapshot=snapshot,
            context_revision=revision,
            context_limited=False,
            model_id="synthetic-model",
            usage={"input_tokens": 4, "output_tokens": 2},
        )
        return (
            OWNER,
            TOPIC,
            started["response"]["response_id"],
            started["token"],
            result,
            snapshot,
            revision,
        )

    return prepare


def test_partial_research_queues_only_new_verbatim_gaps_with_existing_limits(env, partial_args):
    _, _, research, chat = env
    configure(research, revision=1, partial_answers_enabled=True)
    first, second, third = "周日  开放吗？", "可以预约吗？", "怎样退订？"

    def ask_partial(prefix, gaps):
        args = partial_args(prefix + "".join(gaps), gaps)
        assert chat.finish(*args)
        assert not chat.finish(*args)
        return research.response_run(OWNER, TOPIC, args[2])["run"]

    run = ask_partial("允许到访吗？", [first, second])
    assert run["policy_revision"] == 2
    assert run["collection"]["supplement"] == dict(
        question=first + " " + second, gap_kind="missing_evidence", request_limit=2, run_seconds=120
    )
    claim = research.claim_source("synthetic")
    assert str(claim["id"]) == run["collection"]["task_id"]
    assert research.payload(claim["id"], claim["lease_token"])["entries"] == [
        dict(kind="url", source_id="web-" + hashlib.sha256(URL.encode()).hexdigest(), url=URL)
    ]
    cancelled = research.cancel_run(OWNER, TOPIC, run["run_id"])["run"]
    assert cancelled["collection"]["state"] == "cancelled"
    repeat = ask_partial("不同的已答部分？", [second, "周日 开放吗？"])
    assert repeat["reason"] == "duplicate_question" and repeat["collection"] is None
    overlap = ask_partial("允许到访吗？", [second, third])
    assert overlap["collection"]["supplement"]["question"] == third
    exhausted = ask_partial("允许到访吗？", ["需要证件吗？"])
    assert exhausted["reason"] == "budget_exhausted" and exhausted["collection"] is None
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (2, 4)


def test_existing_policy_does_not_collect_partial_answers_without_new_opt_in(env, partial_args):
    _, _, research, chat = env
    args = partial_args("允许到访吗？需要预约吗？", ["需要预约吗？"])
    assert chat.finish(*args)
    assert research.response_run(OWNER, TOPIC, args[2]) == {"run": None}
    policy = research.get_research_policy(OWNER, TOPIC)
    assert policy["trigger"] == "no_candidates"
    assert (policy["started_runs"], policy["allocated_requests"]) == (0, 0)


def test_no_candidate_trigger_deduplicates_gaps_queued_by_partial_answer(env, partial_args):
    _, _, research, chat = env
    gap_a, gap_b = "周日开放吗？", "可以预约吗？"
    configure(research, revision=1, partial_answers_enabled=True)
    args = partial_args(f"主题查询？{gap_a}{gap_b}", [gap_a, gap_b])
    assert chat.finish(*args)
    partial_run = research.response_run(OWNER, TOPIC, args[2])["run"]
    assert partial_run["decision"] == "queued"

    # The same gap returned through the legacy no-candidate trigger is already covered.
    conversation_id = str(uuid4())
    chat.create_conversation(OWNER, TOPIC, conversation_id, "合成跨触发去重会话")
    started = chat.begin(OWNER, TOPIC, conversation_id, str(uuid4()), gap_a, str(uuid4()))
    context = chat.context(OWNER, TOPIC, conversation_id)
    result = assess_evidence(dict(status="insufficient_evidence", citations=[]), 0)
    result.update(
        snapshot=context["snapshot"],
        context_revision=context["revision"],
        context_limited=False,
        model_id=None,
        usage={"input_tokens": 0, "output_tokens": 0},
    )
    assert chat.finish(
        OWNER,
        TOPIC,
        started["response"]["response_id"],
        started["token"],
        result,
        context["snapshot"],
        context["revision"],
    )
    repeated = research.response_run(OWNER, TOPIC, started["response"]["response_id"])["run"]
    assert repeated["reason"] == "duplicate_question"
    assert repeated["collection"] is None

    # Reusing the complete joined supplement from its receipt also deduplicates.
    combined = gap_a + " " + gap_b
    combined_conversation = str(uuid4())
    chat.create_conversation(OWNER, TOPIC, combined_conversation, "合成完整补采问题去重会话")
    started = chat.begin(OWNER, TOPIC, combined_conversation, str(uuid4()), combined, str(uuid4()))
    context = chat.context(OWNER, TOPIC, combined_conversation)
    result = assess_evidence(dict(status="insufficient_evidence", citations=[]), 0)
    result.update(
        snapshot=context["snapshot"],
        context_revision=context["revision"],
        context_limited=False,
        model_id=None,
        usage={"input_tokens": 0, "output_tokens": 0},
    )
    assert chat.finish(
        OWNER,
        TOPIC,
        started["response"]["response_id"],
        started["token"],
        result,
        context["snapshot"],
        context["revision"],
    )
    repeated_combined = research.response_run(OWNER, TOPIC, started["response"]["response_id"])[
        "run"
    ]
    assert repeated_combined["reason"] == "duplicate_question"
    assert repeated_combined["collection"] is None
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (1, 2)


def test_joined_overlap_supplement_receipt_deduplicates_across_triggers(env, partial_args):
    _, _, research, chat = env
    gap_a, gap_b, gap_c = "周日开放吗？", "可以  预约吗？", "需要带证件吗？"
    configure(research, revision=1, partial_answers_enabled=True, total_request_limit=10)

    first = partial_args("先核对开放时间？" + gap_a, [gap_a])
    assert chat.finish(*first)
    assert research.response_run(OWNER, TOPIC, first[2])["run"]["decision"] == "queued"

    second = partial_args("核对预约与证件？" + gap_a + gap_b + gap_c, [gap_a, gap_b, gap_c])
    assert chat.finish(*second)
    supplement = research.response_run(OWNER, TOPIC, second[2])["run"]
    assert supplement["collection"]["supplement"]["question"] == gap_b + " " + gap_c

    # Reusing the actual overlap-filtered receipt question cannot reserve again.
    _, repeated = ask_no_candidates_with_context(env, gap_b + " " + gap_c)
    assert repeated["reason"] == "duplicate_question"
    assert repeated["collection"] is None

    # The original full gap list was never itself submitted as one task.
    _, original_aggregate = ask_no_candidates_with_context(env, gap_a + " " + gap_b + " " + gap_c)
    assert original_aggregate["decision"] == "queued"
    assert original_aggregate["collection"]["supplement"]["question"] == (
        " ".join((gap_a + " " + gap_b + " " + gap_c).split())
    )
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (3, 6)


def test_partial_trigger_deduplicates_question_queued_by_no_candidate(env, partial_args):
    _, _, research, chat = env
    gap_a, gap_b = "周日开放吗？", "可以预约吗？"
    configure(research, revision=1, partial_answers_enabled=True)

    _, first = ask_no_candidates_with_context(env, gap_a + " " + gap_b)
    assert first["decision"] == "queued"

    repeated = partial_args("主题查询？" + gap_a + gap_b, [gap_a, gap_b])
    assert chat.finish(*repeated)
    run = research.response_run(OWNER, TOPIC, repeated[2])["run"]
    assert run["reason"] == "duplicate_question"
    assert run["collection"] is None
    policy = research.get_research_policy(OWNER, TOPIC)
    assert (policy["started_runs"], policy["allocated_requests"]) == (1, 2)


def test_queue_007_upgrade_preserves_existing_grants_and_disables_partial_answers(
    env, partial_args
):
    dsn, _, research, chat = env
    args = partial_args("资料室在哪里？还能预约吗？", ["还能预约吗？"])
    research.set_research_policy(
        OWNER,
        TOPIC,
        1,
        enabled=True,
        partial_answers_enabled=False,
        urls=[URL],
        max_runs=5,
        per_run_request_limit=2,
        total_request_limit=4,
        run_seconds=120,
        ttl_seconds=600,
    )
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "UPDATE vka_research.policies SET started_runs=1,allocated_requests=2 "
            "WHERE owner_id=%s AND scope_id=%s",
            (OWNER, TOPIC),
        )
    # Model a database stopped on queue migration 006 with an existing grant row.
    with psycopg.connect(dsn) as conn:
        conn.execute("ALTER TABLE vka_research.policies DROP COLUMN partial_answers_enabled")
        conn.execute(
            "DELETE FROM vka_queue.migrations "
            "WHERE version='007_partial_answer_research_opt_in.sql'"
        )
    QueueRepository(dsn).migrate()

    policy = research.get_research_policy(OWNER, TOPIC)
    assert policy["revision"] == 2
    assert (policy["started_runs"], policy["allocated_requests"]) == (1, 2)
    assert policy["trigger"] == "no_candidates"
    assert sql(
        dsn,
        "SELECT partial_answers_enabled FROM vka_research.policies "
        "WHERE owner_id=%s AND scope_id=%s",
        (OWNER, TOPIC),
    ) == [(False,)]
    assert chat.finish(*args)
    assert research.response_run(OWNER, TOPIC, args[2]) == {"run": None}


def test_partial_research_rejects_invalid_stale_and_disabled(env, partial_args):
    from vka_core.chat_store import ChatError

    dsn, _, research, chat = env
    configure(research, revision=1, partial_answers_enabled=True)
    args = partial_args("允许到访吗？需要预约吗？", ["需要预约吗？"])
    result = args[4]
    for change in (
        {"unanswered_questions": []},
        {"unanswered_questions": ["问题中没有这句话"]},
        {"evidence_assessment": {"outcome": "citations_validated", "provided_count": 0}},
        {"citations": []},
    ):
        with pytest.raises(ChatError, match="invalid_request"):
            chat.finish(*args[:4], result | change, *args[5:])
    assert chat.get_response(OWNER, TOPIC, args[2])["state"] == "running"
    # A once valid result misses its response deadline before finish.
    sql(
        dsn,
        "UPDATE vka_chat.responses SET deadline_at=clock_timestamp() "
        "WHERE response_id=%s RETURNING state",
        (args[2],),
    )
    assert not chat.finish(*args)
    assert research.response_run(OWNER, TOPIC, args[2])["run"] is None
    configure(
        research,
        revision=2,
        enabled=False,
        urls=[],
        max_runs=0,
        per_run_request_limit=0,
        total_request_limit=0,
        run_seconds=0,
        ttl_seconds=0,
    )
    args = partial_args("允许到访吗？需要预约吗？", ["需要预约吗？"])
    assert chat.finish(*args)
    assert research.runs(OWNER, TOPIC) == {"runs": [], "has_more": False}
