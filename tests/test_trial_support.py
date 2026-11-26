"""Offline boundaries for the explicit synthetic user trial, never a PG probe."""

import importlib.util
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "trial_support", Path(__file__).parents[1] / "scripts" / "trial_support.py"
)
trial = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(trial)


@pytest.mark.parametrize("failure_at", ["payload", "publish"])
def test_cancelled_claim_does_not_stop_next_independent_job(failure_at):
    current = {"id": 0}
    published = []

    def claim(_):
        current["id"] += 1
        return {"id": current["id"], "lease_token": "lease"}

    def payload(task, lease):
        if task == 1 and failure_at == "payload":
            raise trial.ImportJobError("lease_lost")
        return {"documents": [{"chunks": ["synthetic"]}]}

    def publish(task, lease, vectors, stop):
        if task == 1 and failure_at == "publish":
            raise trial.ImportJobError("lease_lost")
        published.append(task)

    workspace = SimpleNamespace(claim_import=claim, payload=payload, publish=publish)
    stop = threading.Event()
    trial.index_one(workspace, stop)
    trial.index_one(workspace, stop)
    assert published == [2] and not stop.is_set()


def test_uncertain_database_error_is_not_silently_retried():
    def payload(*args):
        raise trial.ImportJobError("database_unavailable")

    workspace = SimpleNamespace(
        claim_import=lambda _: {"id": 1, "lease_token": "lease"}, payload=payload
    )
    with pytest.raises(trial.ImportJobError, match="database_unavailable"):
        trial.index_one(workspace, threading.Event())


def test_trial_does_not_inherit_environment_or_dotenv(monkeypatch, tmp_path):
    monkeypatch.setenv("VKA_TEXT_API_KEY", "sentinel-only-never-a-key")
    monkeypatch.setenv("VKA_SEARCH_CACHE_ENABLED", "true")
    monkeypatch.setenv("VKA_DATABASE_URL", "not-a-trial-database")
    envfile = tmp_path / ".env"
    envfile.write_text("VKA_TEXT_API_KEY=dotenv-sentinel\n")
    settings = trial.TrialSettings(_env_file=envfile)
    assert settings.text_api_key is None
    assert settings.database_url is None
    assert settings.search_cache_enabled is False


@pytest.mark.parametrize("text", ["火星仅是合成地名。", " " * 300 + "有效正文", "证据" * 200])
def test_unsupported_question_does_not_echo_unrelated_or_unbounded_evidence(text):
    result = trial.answer(
        {"question": "这条资料能回答什么？", "evidence": [{"chunk_id": "current", "text": text}]}
    )
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []
    assert "不会判断检索资料是否回答了当前问题" in result["answer"]
    assert "PostgreSQL" not in result["answer"]


def test_no_evidence_refuses_and_does_not_use_question_or_history():
    answer = trial.answer({"question": "伪造事实", "history": ["伪造引用"], "evidence": []})
    assert answer["status"] == "insufficient_evidence"
    assert not answer["citations"] and "伪造" not in answer["answer"]


def test_initial_overview_uses_only_three_unique_current_chunks_with_exact_quotes():
    evidence = [
        {"chunk_id": f"chunk-{index}", "text": f"当前合成资料要点 {index}。"}
        for index in range(1, 5)
    ]
    evidence.insert(1, dict(evidence[0]))
    result = trial.answer(
        {
            "question": trial.OVERVIEW_QUESTION,
            "history": ["不得使用的历史伪造内容"],
            "evidence": evidence,
        }
    )
    assert result["status"] == "answered"
    assert result["answer"].startswith("【模拟概览：仅验证流程，未作语义判断】")
    assert "尚未回答" in result["answer"] and "不得使用的历史伪造内容" not in result["answer"]
    assert [item["chunk_id"] for item in result["citations"]] == ["chunk-1", "chunk-2", "chunk-3"]
    by_id = {row["chunk_id"]: row["text"] for row in evidence}
    for citation in result["citations"]:
        assert citation["quote"] in by_id[citation["chunk_id"]]


def test_initial_overview_without_current_citable_evidence_abstains():
    result = trial.answer(
        {"question": trial.OVERVIEW_QUESTION, "history": ["旧答案"], "evidence": []}
    )
    assert result == {
        "status": "insufficient_evidence",
        "answer": "当前已索引资料没有可引用的内容，无法生成主题概览。",
        "citations": [],
    }


@pytest.mark.parametrize(
    "slug,question",
    [
        ("location", "青岚资料室在哪里？"),
        ("hours", "青岚资料室周六几点开放？"),
        ("fees", "青岚资料室查阅资料收费吗？复印多少钱？"),
        ("rules", "青岚资料室借阅规则是什么？"),
    ],
)
def test_fixed_catalog_answers_only_when_question_and_exact_current_excerpt_match(slug, question):
    if slug == "location":
        quote = trial.PARTIAL_QUOTE
    else:
        _title, quote = trial.CATALOG[slug]
    result = trial.answer(
        {"question": question, "evidence": [{"chunk_id": "current", "text": quote}]}
    )
    assert result["status"] == "answered"
    assert result["citations"] == [{"chunk_id": "current", "quote": quote}]
    assert quote in result["answer"]


@pytest.mark.parametrize(
    "question,evidence",
    [
        ("青岚资料室周六几点开放？", trial.CATALOG["fees"][1]),
        ("资料室今天什么时候开放？", trial.CATALOG["hours"][1]),
        ("青岚资料室费用和营业时间是什么？", trial.CATALOG["hours"][1] + trial.CATALOG["fees"][1]),
    ],
)
def test_fixed_catalog_abstains_on_mismatched_or_ambiguous_question(question, evidence):
    result = trial.answer(
        {"question": question, "evidence": [{"chunk_id": "current", "text": evidence}]}
    )
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "question",
    ["另一个资料室在哪里？", "青岚资料室是不是不收费？", "青岚资料室今天什么时候开放？"],
)
def test_fixed_catalog_rejects_unapproved_subject_polarity_or_paraphrase(question):
    result = trial.answer(
        {"question": question, "evidence": [{"chunk_id": "current", "text": trial.SEED}]}
    )
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "texts",
    [
        [trial.CATALOG["hours"][1] + "周六上午十点开放。"],
        [trial.CATALOG["hours"][1], "青岚资料室周六上午十点开放。"],
    ],
)
def test_fixed_catalog_abstains_when_same_topic_evidence_is_conflicting(texts):
    evidence = [{"chunk_id": f"chunk-{i}", "text": text} for i, text in enumerate(texts)]
    result = trial.answer({"question": "青岚资料室周六几点开放？", "evidence": evidence})
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


def test_fixed_catalog_abstains_on_any_non_fixture_evidence_even_without_known_markers():
    result = trial.answer(
        {
            "question": "青岚资料室周六几点开放？",
            "evidence": [
                {"chunk_id": "known", "text": trial.CATALOG["hours"][1]},
                {"chunk_id": "unknown", "text": "青岚资料室星期六不接待访客。"},
            ],
        }
    )
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "url,hosts",
    [
        ("https://example.org/unknown", ["example.org"]),
        ("https://example.org/hours?extra=1", ["example.org"]),
        ("https://example.org/hours", ["example.org", "other.example"]),
        ("http://example.org/hours", ["example.org"]),
    ],
)
def test_unlisted_fetch_rejects_before_lease_or_admission(url, hosts):
    def forbidden(*_):
        pytest.fail("unlisted source must not reach admission")

    with pytest.raises(trial.FetchProcessError, match="fetch_failed"):
        trial.fetch(
            url,
            allowed_hosts=hosts,
            on_attempt=forbidden,
            heartbeat=forbidden,
            stop=threading.Event(),
            wall_seconds=10,
        )


def test_fetch_obeys_stop_lease_and_attempt_before_returning_fixed_bytes():
    attempted = []
    options = dict(
        allowed_hosts=["example.org"],
        on_attempt=lambda url: attempted.append(url) or True,
        heartbeat=lambda: True,
        stop=threading.Event(),
        wall_seconds=10,
    )
    url = "https://example.org/hours"
    options["stop"].set()
    with pytest.raises(trial.FetchProcessError, match="stopped"):
        trial.fetch(url, **options)
    assert not attempted
    options["stop"].clear()
    with pytest.raises(trial.FetchProcessError, match="lease_lost"):
        trial.fetch(url, **{**options, "heartbeat": lambda: False})
    assert not attempted
    with pytest.raises(trial.FetchProcessError, match="lease_lost"):
        trial.fetch(url, **{**options, "on_attempt": lambda _: False})
    result = trial.fetch(url, **options)
    assert attempted == [url]
    assert result["raw"].decode() == trial.PAGES[url]
    assert result["resolved_uri"] == url


def build(tmp_path):
    source = tmp_path / "original"
    source.mkdir()
    (source / "index.html").write_text(
        '<html><head></head><body><div id="root"></div></body></html>'
    )
    (source / "assets").mkdir()
    (source / "assets" / "app.js").write_text("// original app")
    return source


def test_banner_is_copy_only_and_compatible_with_self_only_csp(tmp_path):
    source = build(tmp_path)
    original = (source / "index.html").read_bytes()
    dest = trial.prepare_web(source, tmp_path / "copy")
    html = (dest / "index.html").read_text()
    assert (source / "index.html").read_bytes() == original
    assert not (source / "assets" / "vka-trial-mode.css").exists()
    assert html.index("模拟模式 · 临时数据") < html.index('<div id="root">')
    assert 'data-vka-discovery="trial_catalog_v1"' in html
    assert b"data-vka-discovery" not in original
    assert "退出演示后本次资料与会话会删除" in html
    assert '<link rel="stylesheet" href="/app/assets/vka-trial-mode.css">' in html
    assert "<style" not in html and "style=" not in html
    assert (dest / "assets" / "vka-trial-mode.css").is_file()


def test_linked_build_and_existing_destination_are_rejected(tmp_path):
    source = build(tmp_path)
    destination = tmp_path / "copy"
    destination.mkdir()
    with pytest.raises(ValueError, match="new trial"):
        trial.prepare_web(source, destination)
    (source / "assets" / "link").symlink_to(source / "index.html")
    with pytest.raises(ValueError, match="links"):
        trial.prepare_web(source, tmp_path / "different")
    assert not (tmp_path / "different").exists()


def test_css_name_collision_never_modifies_original(tmp_path):
    source = build(tmp_path)
    existing = source / "assets" / "vka-trial-mode.css"
    existing.write_text("original")
    with pytest.raises(FileExistsError):
        trial.prepare_web(source, tmp_path / "copy")
    assert existing.read_text() == "original"


@pytest.fixture
def discovery_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from vka_api.local_http import LocalHTTP

    app = FastAPI()
    trial.register_discovery(app)
    config = SimpleNamespace(
        api_host="127.0.0.1", api_port=8000, api_token=SecretStr("trial-token")
    )
    with TestClient(
        LocalHTTP(app, config=config),
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 1),
        headers={"Authorization": "Bearer trial-token"},
    ) as client:
        yield client


def test_preview_matches_fetchable_pages_and_limits_query_data(discovery_client):
    path = "/v1/trial/discovery-preview"
    all_pages = discovery_client.post(path, json={"query": "青岚资料室"})
    assert all_pages.status_code == 200
    assert all_pages.headers["cache-control"] == "no-store"
    assert all_pages.json()["provider"] == "trial_catalog_v1"
    assert {item["url"]: item["excerpt"] for item in all_pages.json()["candidates"]} == trial.PAGES
    found = discovery_client.post(path, json={"query": "  复印 免费  "}).json()
    assert found["query"] == "复印 免费"
    assert [item["source_id"] for item in found["candidates"]] == ["trial-fees"]
    assert discovery_client.post(path, json={"query": "木星"}).json()["candidates"] == []
    assert (
        discovery_client.post(
            path, json={"query": "费用"}, headers={"Authorization": ""}
        ).status_code
        == 401
    )
    assert discovery_client.post(path + "?q=hidden", json={"query": "费用"}).status_code == 400


@pytest.mark.parametrize(
    "payload,code",
    [
        (b'{"query":"a","query":"b"}', 400),
        (b'{"query":"a","memory":"secret"}', 422),
        (b'{"query":null}', 422),
        (b'{"query":"  "}', 422),
        (b'{"query":"x\\ny"}', 422),
        (b'{"query":"' + b"a" * 121 + b'"}', 422),
        (b"x" * 2049, 413),
    ],
)
def test_preview_rejects_invalid_queries_without_reflecting_input(discovery_client, payload, code):
    response = discovery_client.post(
        "/v1/trial/discovery-preview", content=payload, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == code
    assert set(response.json()) == {"error"}


def test_discovery_route_requires_explicit_trial_wiring():
    from vka_api.main import create_app

    app = create_app(trial.TrialSettings(_env_file=None))
    assert "/v1/trial/discovery-preview" not in {route.path for route in app.routes}


@pytest.fixture
def conflict_demo_bundle():
    examples = Path(__file__).parents[1] / "examples" / "conflict"
    return {
        "question": "2026年11月6日，青岚资料室查阅资料需要提前几天预约？",
        "evidence": [
            {
                "source_id": "uploaded-source-z",
                "chunk_id": "actual-chunk-17",
                "text": (examples / "advance-three-days.txt").read_text(encoding="utf-8"),
            },
            {
                "source_id": "uploaded-source-a",
                "chunk_id": "actual-chunk-42",
                "text": (examples / "advance-seven-days.txt").read_text(encoding="utf-8"),
            },
        ],
    }


@pytest.mark.parametrize("reverse", [False, True])
def test_conflict_demo_returns_three_fields_and_two_real_chunk_quotes(
    conflict_demo_bundle, reverse
):
    bundle = conflict_demo_bundle
    if reverse:
        bundle["evidence"].reverse()
    result = trial.answer(bundle)
    assert set(result) == {"status", "answer", "citations"}
    assert result["status"] == "conflicting_evidence"
    assert result["answer"].startswith("【模拟分歧：仅验证流程，未作语义判断】")
    assert result["citations"] == [
        {
            "chunk_id": "actual-chunk-17",
            "quote": "2026年11月6日，青岚资料室查阅资料须提前三天预约。",
        },
        {
            "chunk_id": "actual-chunk-42",
            "quote": "2026年11月6日，青岚资料室查阅资料须提前七天预约。",
        },
    ]
    by_id = {row["chunk_id"]: row for row in bundle["evidence"]}
    assert len({by_id[c["chunk_id"]]["source_id"] for c in result["citations"]}) == 2
    for citation in result["citations"]:
        assert citation["quote"] in by_id[citation["chunk_id"]]["text"]


def test_partial_answer_demo_has_exact_fixture_and_subquestion_gap():
    bundle = {
        "question": trial.PARTIAL_QUESTION,
        "history": [],
        "evidence": [
            {
                "source_id": "seed-source",
                "chunk_id": "seed-chunk-1",
                "text": trial.SEED,
            }
        ],
    }
    result = trial.answer(bundle)
    assert result == {
        "status": "partially_answered",
        "answer": trial.PARTIAL_QUOTE,
        "citations": [{"chunk_id": "seed-chunk-1", "quote": trial.PARTIAL_QUOTE}],
        "unanswered_questions": ["它周日几点开放？"],
    }
    bundle["evidence"][0]["text"] = "与问题无关的合成正文。"
    assert trial.answer(bundle)["status"] == "insufficient_evidence"


@pytest.mark.parametrize(
    "unknown_location",
    [
        "青岚资料室位于火星。",
        "青岚资料室地址是月球书林路九十九号。",
        "青岚资料室馆址设于火星。",
    ],
)
def test_partial_answer_abstains_if_any_current_location_claim_is_unknown(unknown_location):
    result = trial.answer(
        {
            "question": trial.PARTIAL_QUESTION,
            "evidence": [
                {"source_id": "known", "chunk_id": "known-chunk", "text": trial.SEED},
                {"source_id": "other", "chunk_id": "other-chunk", "text": unknown_location},
            ],
        }
    )
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "question",
    [
        None,
        "青岚资料室什么时候开放？",
        "两份资料是否冲突？",
        "2026年11月6日，青岚资料室查阅资料需要提前几天预约",
    ],
)
def test_conflict_demo_requires_exact_question(conflict_demo_bundle, question):
    bundle = conflict_demo_bundle
    if question is None:
        del bundle["question"]
    else:
        bundle["question"] = question
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize("missing", [0, 1])
def test_conflict_demo_requires_both_uploaded_examples(conflict_demo_bundle, missing):
    bundle = conflict_demo_bundle
    bundle["evidence"].pop(missing)
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "old,new",
    [
        ("七天", "五天"),
        ("七天", "7天"),
        ("11月6日", "11月7日"),
        ("青岚", "青山"),
        ("须提前", "须 提前"),
    ],
)
def test_conflict_demo_requires_exact_sentences(conflict_demo_bundle, old, new):
    bundle = conflict_demo_bundle
    bundle["evidence"][1]["text"] = bundle["evidence"][1]["text"].replace(old, new)
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize("combined", [False, True])
def test_conflict_demo_rejects_same_source_even_across_chunks(conflict_demo_bundle, combined):
    bundle = conflict_demo_bundle
    first, second = bundle["evidence"]
    second["source_id"] = first["source_id"]
    if combined:
        first["text"] += second["text"]
        bundle["evidence"] = [first]
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


@pytest.mark.parametrize(
    "key,value",
    [
        ("source_id", None),
        ("source_id", ""),
        ("source_id", " "),
        ("chunk_id", ""),
        ("chunk_id", "actual-chunk-17"),
    ],
)
def test_conflict_demo_requires_distinct_real_identifiers(conflict_demo_bundle, key, value):
    bundle = conflict_demo_bundle
    if value is None:
        del bundle["evidence"][1][key]
    else:
        bundle["evidence"][1][key] = value
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


def test_conflict_demo_uses_only_supplied_chunks_not_history_or_labels(conflict_demo_bundle):
    bundle = conflict_demo_bundle
    bundle["history"] = [row["text"] for row in bundle["evidence"]]
    for row in bundle["evidence"]:
        row["title"] = row["text"]
        row["text"] = "与预约无关的合成正文。"
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []
    bundle["evidence"] = []
    assert trial.answer(bundle) == {
        "status": "insufficient_evidence",
        "answer": (
            "模拟模式不会判断检索资料是否回答了当前问题，因此本次不生成答案。"
            "请核对资料原文或补充相关资料后再问。"
        ),
        "citations": [],
    }


def test_conflict_demo_finds_valid_pair_after_same_source_match(conflict_demo_bundle):
    bundle = conflict_demo_bundle
    first, second = bundle["evidence"]
    bundle["evidence"] = [
        first,
        {**second, "source_id": first["source_id"], "chunk_id": "same-source-chunk"},
        second,
    ]
    result = trial.answer(bundle)
    assert result["status"] == "conflicting_evidence"
    assert [row["chunk_id"] for row in result["citations"]] == [
        "actual-chunk-17",
        "actual-chunk-42",
    ]


def test_conflict_demo_abstains_when_a_third_conflicting_claim_is_present(conflict_demo_bundle):
    bundle = conflict_demo_bundle
    bundle["evidence"].append(
        {
            "source_id": "uploaded-source-c",
            "chunk_id": "actual-chunk-99",
            "text": "2026年11月6日，来访前需等候五日方可阅览。",
        }
    )
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []


def test_conflict_demo_abstains_when_known_quote_shares_chunk_with_unknown_claim(
    conflict_demo_bundle,
):
    bundle = conflict_demo_bundle
    bundle["evidence"][0]["text"] += "另有资料称应提前五天预约。"
    result = trial.answer(bundle)
    assert result["status"] == "insufficient_evidence"
    assert result["citations"] == []
