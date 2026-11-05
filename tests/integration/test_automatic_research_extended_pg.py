"""DEV-023 causal tests on owned disposable PG; no network or model calls."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from vka_core.authorized_chat import AuthorizedChatRepository
from vka_core.chat_contracts import INSUFFICIENT_ANSWERS
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.privacy import PrivacyRepository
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
