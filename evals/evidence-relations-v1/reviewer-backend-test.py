"""DEV036 independent, offline review. Real router/service, synthetic repository only."""

import copy
import hashlib
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.local_http import LocalHTTP
from vka_api.search_routes import router
from vka_core.embedding_eval import PROFILE
from vka_core.evidence_relations import relation_view
from vka_core.index_lifecycle import IndexSnapshotChanged
from vka_core.local_search import SearchService
from vka_core.vector_store import TopicPurged, VectorError

OUT = Path(__file__).parent
G = "12345678-abcd-1234-abcd-123456789abc"
G2 = "22345678-abcd-1234-abcd-123456789abc"
TOKEN = "reviewer-synthetic-token-" * 2
BASE = "/v1/topics/topic-a"
Q1 = "【关系： 青岚资料室 ｜ 位于 ｜ 书林路 】"
Q2 = "【关系：书林路｜属于｜城区】"
TEXT = "😀e\u0301前缀" + Q1 + "\n" + Q2
DOCUMENT = "序" * 23 + TEXT


def row(text=TEXT, start=23, key="a", source="source-a"):
    return dict(chunk_id=key * 64, source_id=source,
                version_sha256=hashlib.sha256(DOCUMENT.encode()).hexdigest(),
                chunker="synthetic-codepoint-v1", ordinal=0,
                start=start, end=start + len(text), text=text)


class Repo:
    def __init__(self):
        self.snapshot = dict(generation_id=G, index_revision=2, data_revision=3, profile_id=PROFILE)
        self.rows = [row(), row(Q1, 28, "b")]
        self.events = []
        self.live = None
        self.missing = set()
        self.failure = None
        self.race = False

    def check(self, stage, owner, topic):
        self.events.append((stage, owner, topic))
        assert owner == "server-owner", "client owner must never override server owner"
        if self.failure == stage:
            raise VectorError("PRIVATE-synthetic-dsn")
        if topic != "topic-a":
            raise IndexSnapshotChanged("foreign topic")

    def status(self, owner, topic):
        self.check("status", owner, topic)
        return dict(self.snapshot, active_generation_id=self.snapshot["generation_id"])

    def acquire(self, owner, topic, profile):
        self.check("acquire", owner, topic)
        assert profile == PROFILE
        self.live = dict(self.snapshot, lease_token="synthetic-private-lease")
        return self.live.copy()

    def search_leased(self, owner, topic, token, profile, vector, k):
        self.check("search", owner, topic)
        return [dict(r, score=0.8) for r in self.rows[:k]]

    def resolve_current_snapshot(self, owner, topic, token, profile, ids):
        self.check("resolve", owner, topic)
        assert token == self.live["lease_token"] and profile == PROFILE
        if self.race:
            raise IndexSnapshotChanged("changed while resolving")
        return [copy.deepcopy(r) for r in self.rows if r["chunk_id"] in ids
                and r["chunk_id"] not in self.missing]

    def release(self, owner, topic, token):
        self.check("release", owner, topic)
        self.live = None


@pytest.fixture(autouse=True)
def no_external_connections(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Review must not connect to PG or network")
    monkeypatch.setattr(psycopg, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


@pytest.fixture
def system():
    repo = Repo()
    encoder = Mock(return_value=[[1.0] + [0.0] * 1023])
    service = SearchService(repo, Path("/synthetic/model"), Path("/synthetic/assets"), encoder=encoder)
    app = FastAPI()
    app.state.settings = SimpleNamespace(api_host="127.0.0.1", api_port=8000,
                                        api_token=SecretStr(TOKEN), api_owner_id="server-owner")
    app.state.search_service = service
    app.include_router(router)
    app.add_middleware(LocalHTTP, config=app.state.settings)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 123),
                    headers={"Authorization": "Bearer " + TOKEN}) as client:
        yield repo, service, client, encoder


def body(repo):
    return dict(snapshot={k: v for k, v in repo.snapshot.items() if k != "profile_id"},
                chunk_ids=[r["chunk_id"] for r in repo.rows])


def error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json() == {"error": {"code": code}}
    assert response.headers["cache-control"] == "no-store"
    assert "PRIVATE" not in response.text and "edges" not in response.json()


def test_full_asgi_search_relations_invalidation_and_export_wire(system):
    repo, _, client, encoder = system
    search = client.post(BASE + "/search", json={"query": "资料室", "k": 10})
    assert search.status_code == 200, search.text
    request = body(repo)
    response = client.post(BASE + "/evidence/relations", json=request)
    assert response.status_code == 200, response.text
    graph = response.json()
    assert graph["snapshot"] == search.json()["snapshot"]
    assert graph["topic_id"] == "topic-a" and graph["paths"] == [[0, 1]]
    assert graph["truncated"] is False and len(graph["edges"]) == 2
    assert graph["edges"][0]["start"] == 28  # astral=1, combining accent=1
    assert graph["edges"][0]["subject"] == "青岚资料室"
    assert graph["edges"][0]["quote"] == Q1
    for e in graph["edges"]:
        r = next(r for r in repo.rows if r["chunk_id"] == e["chunk_id"])
        assert r["text"][e["start"] - r["start"]:e["end"] - r["start"]] == e["quote"]
        assert DOCUMENT[e["start"]:e["end"]] == e["quote"]
        assert hashlib.sha256(DOCUMENT.encode()).hexdigest() == e["version_sha256"]
        assert e["end"] - e["start"] == len(e["quote"])
    assert encoder.call_count == 1 and repo.live is None
    assert "lease_token" not in response.text and "owner_id" not in response.text
    assert response.headers["cache-control"] == "no-store"
    repo.snapshot["data_revision"] += 1
    stale = client.post(BASE + "/evidence/relations", json=request)
    error(stale, 409, "snapshot_changed")
    assert repo.live is None and encoder.call_count == 1
    (OUT / "reviewer-wire.json").write_text(json.dumps(
        dict(search=search.json(), request=request, relations=graph, stale=stale.json()),
        ensure_ascii=False, indent=2) + "\n")


@pytest.mark.parametrize("field,value", [("generation_id", G2), ("index_revision", 4),
                                         ("data_revision", 5), ("index_revision", 2 + 2)])
def test_stale_snapshot_and_aba_refused(system, field, value):
    repo, _, client, encoder = system
    request = body(repo)
    repo.snapshot[field] = value
    error(client.post(BASE + "/evidence/relations", json=request), 409, "snapshot_changed")
    assert repo.live is None and "resolve" not in [e[0] for e in repo.events]
    encoder.assert_not_called()


def test_wrong_active_profile_rejected_before_lease(system):
    repo, _, client, _ = system
    repo.snapshot["profile_id"] = "forged-profile"
    error(client.post(BASE + "/evidence/relations", json=body(repo)), 409, "profile_mismatch")
    assert [e[0] for e in repo.events] == ["status"]


def test_foreign_topic_rejected_with_server_owner(system):
    repo, _, client, _ = system
    error(client.post("/v1/topics/foreign/evidence/relations", json=body(repo)),
          409, "snapshot_changed")
    assert repo.events == [("status", "server-owner", "foreign")]


@pytest.mark.parametrize("change", ["missing-one", "missing-all", "unknown-id", "race"])
def test_no_partial_graph_on_missing_forged_or_racing_evidence(system, change):
    repo, _, client, encoder = system
    request = body(repo)
    if change == "missing-one":
        repo.missing = {repo.rows[1]["chunk_id"]}
    elif change == "missing-all":
        repo.missing = set(request["chunk_ids"])
    elif change == "unknown-id":
        request["chunk_ids"].append("f" * 64)
    else:
        repo.race = True
    error(client.post(BASE + "/evidence/relations", json=request), 409, "snapshot_changed")
    assert repo.live is None
    encoder.assert_not_called()


@pytest.mark.parametrize("stage", ["status", "acquire", "resolve", "release"])
def test_storage_failure_never_returns_graph(system, stage):
    repo, _, client, _ = system
    repo.failure = stage
    error(client.post(BASE + "/evidence/relations", json=body(repo)),
          503, "retrieval_unavailable")
    if stage in {"resolve", "release"}:
        assert repo.events[-1][0] == "release"


@pytest.mark.parametrize("field", ["owner_id", "owner", "topic_id", "profile_id", "edges"])
def test_client_cannot_inject_scope_or_graph(system, field):
    repo, _, client, _ = system
    request = body(repo) | {field: "forged"}
    error(client.post(BASE + "/evidence/relations", json=request), 422, "invalid_body")
    assert repo.events == []


@pytest.mark.parametrize("field", ["owner_id", "topic_id", "profile_id", "lease_token"])
def test_client_snapshot_scope_injection_rejected(system, field):
    repo, _, client, _ = system
    request = body(repo)
    request["snapshot"][field] = "forged"
    error(client.post(BASE + "/evidence/relations", json=request), 422, "invalid_body")
    assert repo.events == []


@pytest.mark.parametrize("ids", [[], ["a" * 64] * 2, ["A" * 64], ["x" * 64],
                                  [f"{i:064x}" for i in range(11)]])
def test_invalid_ids_rejected_before_repository(system, ids):
    repo, _, client, _ = system
    error(client.post(BASE + "/evidence/relations", json=body(repo) | {"chunk_ids": ids}),
          422, "invalid_body")
    assert repo.events == []


def test_auth_and_query_boundary(system):
    repo, _, client, _ = system
    error(client.post(BASE + "/evidence/relations", json=body(repo),
                      headers={"Authorization": "Bearer forged"}), 401, "unauthorized")
    error(client.post(BASE + "/evidence/relations?owner_id=foreign", json=body(repo)),
          400, "invalid_query")
    assert repo.events == []


def test_purged_topic_maps_to_410(system):
    repo, _, client, _ = system
    def purged(*args):
        raise TopicPurged("synthetic")
    repo.status = purged
    error(client.post(BASE + "/evidence/relations", json=body(repo)), 410, "topic_purged")


@pytest.mark.parametrize("text", [
    "自然语言 A 位于 B", "关系：A｜在｜B】", "【关系：A｜在｜B", "【关系:A｜在｜B】",
    "【关系：A|在|B】", "【关系：A｜在｜B｜C】", "【关系： ｜在｜B】", "【关系：A｜在｜A】",
    *[f"【关系：A{c}｜在｜B】" for c in ["\n", "\r", "\t", "\x00", "\x7f", "\u200b", "\u202e", "\ud800", "\u2028", "\u2029"]],
])
def test_incomplete_forged_and_forbidden_markers_do_not_create_edges(text):
    assert relation_view([row(text)]) == ([], [], False)


@pytest.mark.parametrize("index,limit", [(0, 64), (1, 32), (2, 64)])
def test_exact_field_boundaries_by_codepoints(index, limit):
    fields = ["A", "在", "B"]
    fields[index] = "🌿" * limit
    edges, _, truncated = relation_view([row("【关系：" + "｜".join(fields) + "】")])
    assert len(edges) == 1 and not truncated
    fields[index] += "🌿"
    assert relation_view([row("【关系：" + "｜".join(fields) + "】")]) == ([], [], False)


def test_overlap_dedup_stable_citation_and_distinct_occurrences():
    rows = [row(Q1, 28, "b"), row(), row(Q1, 500, "c"), row(Q1, 28, "d", "source-b")]
    expected = relation_view(rows)
    assert relation_view(list(reversed(rows))) == expected
    assert len(expected[0]) == 4
    assert expected[0][0]["chunk_id"] == "a" * 64


@pytest.mark.parametrize("count,truncated", [(16, False), (17, True)])
def test_edge_limit_is_exact(count, truncated):
    edges, paths, cut = relation_view([row("".join(f"【关系：A｜在｜B{i}】" for i in range(count)))])
    assert len(edges) == 16 and paths == [] and cut == truncated


@pytest.mark.parametrize("outgoing,truncated", [(3, False), (4, True)])
def test_path_limit_exact_and_cycle_rejection(outgoing, truncated):
    text = "".join(f"【关系：A{i}｜到｜B】" for i in range(4))
    text += "".join(f"【关系：B｜到｜C{i}】" for i in range(outgoing))
    edges, paths, cut = relation_view([row(text)])
    assert len(paths) == 12 and cut == truncated
    assert len({tuple(p) for p in paths}) == 12
    for i, j in paths:
        assert edges[i]["object"] == edges[j]["subject"]
        assert edges[i]["subject"] != edges[j]["object"]
    edges, paths, cut = relation_view([row("【关系：A｜到｜B】【关系：B｜到｜A】【关系：A｜到｜A】")])
    assert len(edges) == 2 and paths == [] and not cut
