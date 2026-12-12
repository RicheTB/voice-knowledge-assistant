"""Automatic scheduling commits with the answer; synthetic sources on private PG."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from vka_core.authorized_chat import AuthorizedChatRepository, AuthorizedChatService
from vka_core.chat_contracts import assess_evidence
from vka_core.chat_store import ChatError
from vka_core.import_jobs import ImportRepository, documents_from_bytes
from vka_core.local_search import SearchError
from vka_core.privacy import PrivacyRepository
from vka_core.research import ResearchRepository
from vka_core.source_extract import extract_source


def setup(dsn):
    p = PrivacyRepository(dsn)
    p.migrate()
    p.create_topic("owner", "topic", "合成自动补采主题")
    repo = ResearchRepository(dsn)
    chat = AuthorizedChatRepository(dsn)
    chat.auto_research_enabled = True
    cid = str(uuid4())
    chat.create_conversation("owner", "topic", cid, "合成测试对话")
    return repo, chat, cid


def grant(repo, **changes):
    repo.set_policy(
        "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )
    return repo.set_research_policy(
        "owner",
        "topic",
        0,
        **(
            dict(
                enabled=True,
                urls=["https://example.org/a"],
                max_runs=2,
                per_run_request_limit=3,
                total_request_limit=6,
                run_seconds=90,
                ttl_seconds=300,
            )
            | changes
        ),
    )


def finish(chat, cid, question="本周开放时间？"):
    key = str(uuid4())
    begun = chat.begin("owner", "topic", cid, key, question, str(uuid4()))
    context = chat.context("owner", "topic", cid)
    result = assess_evidence(dict(status="insufficient_evidence", citations=[]), 0)
    result.update(
        snapshot=context["snapshot"],
        context_revision=context["revision"],
        model_id=None,
        usage={"input_tokens": 0, "output_tokens": 0},
    )
    args = (
        "owner",
        "topic",
        begun["response"]["response_id"],
        begun["token"],
        result,
        context["snapshot"],
        context["revision"],
    )
    assert chat.finish(*args)
    assert not chat.finish(*args)
    return begun["response"]["response_id"]


def test_automatic_research_finish_atomic_and_collect_index(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    grant(repo)
    rid = finish(chat, cid, "本周\n开放\t时间？")
    run = repo.response_run("owner", "topic", rid)["run"]
    assert run["decision"] == "queued"
    assert run["collection"]["supplement"]["question"] == "本周 开放 时间？"
    key = f"research-reanswer:{rid}:1:2"

    def retry(question="本周\n开放\t时间？"):
        return chat.begin("owner", "topic", cid, key, question, str(uuid4()))

    with pytest.raises(ChatError):
        retry()
    task = repo.claim_source("synthetic-worker")
    assert str(task["id"]) == run["collection"]["task_id"]
    payload = repo.payload(task["id"], task["lease_token"])
    entry = payload["entries"][0]
    assert entry["url"] == "https://example.org/a"
    repo.admit_request(task["id"], task["lease_token"], entry["url"])
    raw = "合成资料室每周六九点开放。".encode()
    repo.store_result(
        task["id"],
        task["lease_token"],
        entry["source_id"],
        raw,
        extract_source(raw, "text/plain"),
        original_uri=entry["url"],
        resolved_uri=entry["url"],
        fetched_at=datetime.now(UTC).isoformat(),
    )
    collected = repo.prepare_index(task["id"], task["lease_token"])
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("synthetic-index")
    assert str(child["id"]) == collected["index"]["task_id"]
    assert imports.publish(child["id"], child["lease_token"], [[1.0] + [0.0] * 1023])[
        "result_current"
    ]
    current = repo.response_run("owner", "topic", rid)["run"]
    assert current["run_id"] == run["run_id"] and current["collection"]["phase"] == "complete"
    assert repo.get_research_policy("owner", "topic")["allocated_requests"] == 3
    with psycopg.connect(pg_dsn) as c:
        assert c.execute("SELECT count(*) FROM vka_billing.operations").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM vka_chat.responses").fetchone() == (1,)
        assert c.execute("SELECT count(*) FROM vka_queue.tasks").fetchone() == (2,)

    with pytest.raises(ChatError):
        retry("不同问题")
    with pytest.raises(ChatError):
        chat.begin("owner", "topic", cid, key[:-1] + "3", "本周\n开放\t时间？", str(uuid4()))
    first = retry()
    assert first["created"]
    with pytest.raises(ChatError):
        chat.begin(
            "owner", "topic", cid, key.replace(":1:", ":2:"), "本周\n开放\t时间？", str(uuid4())
        )
    replay = retry()
    assert not replay["created"]
    assert first["response"]["response_id"] == replay["response"]["response_id"]


def test_automatic_research_no_grant_or_feature_gate_no_schedule(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    rid = finish(chat, cid)
    assert repo.response_run("owner", "topic", rid) == {"run": None}
    grant(repo)
    chat.auto_research_enabled = False
    rid = finish(chat, cid, "另一个问题")
    assert repo.response_run("owner", "topic", rid) == {"run": None}
    assert repo.get_research_policy("owner", "topic")["started_runs"] == 0


def test_automatic_research_budget_dedup_and_explicit_stop(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    grant(repo, max_runs=1)
    first = finish(chat, cid)
    same = finish(chat, cid)
    another = finish(chat, cid, "另一个问题")
    assert repo.response_run("owner", "topic", first)["run"]["decision"] == "queued"
    assert repo.response_run("owner", "topic", same)["run"]["reason"] == "duplicate_question"
    assert repo.response_run("owner", "topic", another)["run"]["reason"] == "budget_exhausted"
    assert repo.get_research_policy("owner", "topic")["started_runs"] == 1
    assert len(repo.runs("owner", "topic")["runs"]) == 3


def test_automatic_research_empty_topic_service_without_encoder_or_model(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    grant(repo)
    search = Mock()
    search.search.side_effect = AssertionError("empty topic must not run encoder")
    service = AuthorizedChatService(chat, search, None)
    response = asyncio.run(service.answer("owner", "topic", cid, "one", "开放时间？"))
    assert response["state"] == "succeeded", response
    assert response["result"]["evidence_assessment"] == {
        "outcome": "no_candidates",
        "provided_count": 0,
    }
    assert response["result"]["snapshot"] is None
    assert (
        repo.response_run("owner", "topic", response["response_id"])["run"]["decision"] == "queued"
    )
    assert asyncio.run(service.answer("owner", "topic", cid, "one", "开放时间？")) == response
    assert repo.get_research_policy("owner", "topic")["started_runs"] == 1
    assert not search.mock_calls


def test_automatic_research_nonempty_unready_is_not_missing_evidence(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    grant(repo)
    # A previous indexing/data transition is not a never-indexed empty topic.
    with psycopg.connect(pg_dsn) as c:
        c.execute(
            "UPDATE vka_vector.scopes SET data_revision=1 "
            "WHERE owner_id='owner' AND scope_id='topic'"
        )
    search = Mock()
    search.search.side_effect = SearchError("index_not_ready")
    response = asyncio.run(
        AuthorizedChatService(chat, search, None).answer("owner", "topic", cid, "one", "开放时间？")
    )
    assert response["state"] == "failed"
    assert repo.response_run("owner", "topic", response["response_id"]) == {"run": None}
    assert repo.get_research_policy("owner", "topic")["started_runs"] == 0


def test_automatic_research_pending_upload_and_import_block_empty(pg_dsn):
    repo, chat, cid = setup(pg_dsn)
    grant(repo)
    assert chat.empty_topic("owner", "topic")
    imports = ImportRepository(pg_dsn)
    docs = documents_from_bytes([{"source_id": "one", "raw": b"synthetic pending import"}])
    item = imports.submit("owner", "topic", docs, "pending")
    assert not chat.empty_topic("owner", "topic")
    imports.cancel_import("owner", "topic", item["task_id"])
    # Cancelled direct imports clear their transient payload and have no raw artifact.
    assert chat.empty_topic("owner", "topic")
    repo.submit_upload("owner", "topic", "two", b"synthetic pending upload", "text/plain", "raw")
    assert not chat.empty_topic("owner", "topic")
    search = Mock()
    search.search.side_effect = SearchError("index_not_ready")
    result = asyncio.run(
        AuthorizedChatService(chat, search, None).answer(
            "owner", "topic", cid, "question", "有什么资料？"
        )
    )
    assert result["state"] == "failed"
    assert repo.runs("owner", "topic") == {"runs": [], "has_more": False}
