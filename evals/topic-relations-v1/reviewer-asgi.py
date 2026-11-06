"""Independent DEV037 counterexamples with a synthetic cursor; never opens PG."""
import hashlib
import json
import socket
import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from vka_api.local_http import LocalHTTP
from vka_api.search_routes import router
from vka_core.embedding_eval import PROFILE
from vka_core.index_lifecycle import IndexRepository
from vka_core.local_search import SearchService
from vka_core.vector_store import TopicPurged, VectorError

OWNER, TOPIC = "review-owner", "topic-a"
GEN = "b10c0ca1-abcd-1234-abcd-123456789abc"
TOKEN = "addc0ca1-abcd-1234-abcd-123456789abc"
URL = f"/v1/topics/{TOPIC}/relations/explore"
AUTH = "reviewer-synthetic-only-" * 2


def fact(a, b):
    return f"【关系：{a}｜至｜{b}】"


def row(number, text):
    return dict(chunk_id=f"{number:064x}", source_id=f"src-{number:02d}", ordinal=0,
                text=text, start=0, end=len(text), chunker="review-v1",
                version_sha256=hashlib.sha256(text.encode()).hexdigest())


class Rows(IndexRepository):
    """Use real read_topic_relation_rows, snapshot comparison and 65th-row check."""
    def __init__(self):
        self.rows = []
        self.database = None
        self.live = False
        self.fault = ""
        self.events = []
        self.snapshot = dict(generation_id=GEN, profile_id=PROFILE, index_revision=4,
                             data_revision=9)

    def status(self, owner, topic, **kwargs):
        assert (owner, topic) == (OWNER, TOPIC)
        return dict(self.snapshot, active_generation_id=GEN if self.fault != "unready" else None)

    def acquire(self, owner, topic, profile):
        assert not self.live and (owner, topic, profile) == (OWNER, TOPIC, PROFILE)
        self.live = True
        self.events = ["acquire"]
        return dict(self.snapshot, lease_token=TOKEN)

    def release(self, owner, topic, token):
        assert self.live and (owner, topic, str(token)) == (OWNER, TOPIC, TOKEN)
        self.live = False
        self.events.append("release")
        return True

    def _transaction(self):
        return nullcontext(self)

    def _lock_scope(self, conn, owner, topic):
        assert self.live and (owner, topic) == (OWNER, TOPIC)
        self.events.append("lock")
        if self.fault == "purged":
            raise TopicPurged("synthetic")

    def _lease(self, conn, owner, topic, token, profile):
        assert self.live and (owner, topic, str(token), profile) == (OWNER, TOPIC, TOKEN, PROFILE)
        self.events.append("lease")
        if self.fault == "expired" and "select" in self.events:
            raise VectorError("synthetic expiry during read")
        return self.snapshot, "synthetic_generation"

    def _scope(self, conn, owner, topic):
        state = self.status(owner, topic)
        if self.fault == "generation":
            state["active_generation_id"] = str(UUID(int=1))
        if self.fault == "aba":
            state["index_revision"] += 2
        if self.fault == "removed":
            state["data_revision"] += 1
        return state

    def execute(self, statement, params):
        assert params == (GEN, PROFILE, OWNER, TOPIC, 65)
        self.events.append("select")
        if self.database is not None:
            # Only adapt PG parameter/cast syntax; run the product's exact joins and filters.
            query = statement.as_string().replace("%s::text", "?").replace("%s", "?")
            return self.database.execute(query, params)
        return SimpleNamespace(fetchall=lambda: self.rows[:params[-1]])


@pytest.fixture
def system(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("network/PG access forbidden")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(psycopg, "connect", forbidden)
    repo = Rows()
    encoder = Mock(side_effect=AssertionError("unexpected encoder call"))
    app = FastAPI()
    app.state.settings = SimpleNamespace(api_host="127.0.0.1", api_port=8000,
                                         api_token=SecretStr(AUTH), api_owner_id=OWNER)
    app.state.search_service = SearchService(repo, Path("."), Path("."), encoder=encoder)
    app.include_router(router)
    app.add_middleware(LocalHTTP, config=app.state.settings)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 9),
                    headers={"Authorization": "Bearer " + AUTH}) as client:
        yield repo, client
    assert not repo.live
    encoder.assert_not_called()


def ask(client, entity=" 根 ", direction="outgoing"):
    return client.post(URL, json=dict(entity=entity, direction=direction))


def ok(response, repo, direction):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    graph = response.json()
    assert graph["snapshot"] == repo.snapshot
    assert graph["direction"] == direction and graph["topic_id"] == TOPIC
    assert graph["schema_version"] == 1
    evidence = graph["evidence"]
    ids = {e["chunk_id"] for e in graph["edges"]}
    assert len(evidence) == len(ids) and {r["chunk_id"] for r in evidence} == ids
    assert all(r in repo.rows for r in evidence)
    by_id = {r["chunk_id"]: r for r in evidence}
    for e in graph["edges"]:
        r = by_id[e["chunk_id"]]
        assert e["source_id"] == r["source_id"] and e["version_sha256"] == r["version_sha256"]
        assert r["text"][e["start"] - r["start"]:e["end"] - r["start"]] == e["quote"]
    assert repo.events == ["acquire", "lock", "lease", "select", "lease", "release"]
    return graph


def test_full_scope_and_factual_direction(system):
    repo, client = system
    repo.rows = [row(i, fact(f"无关{i}", "旁支")) for i in range(62)]
    repo.rows += [row(62, "🌱" + fact("根", "桥") + fact("桥", "终") + fact("桥", "根")),
                  row(63, fact("前", "根") + fact("源", "前") + fact("根", "根"))]
    wire = {}
    for direction, direct, hops in [
        ("outgoing", {("根", "桥")}, {("根", "桥", "终")}),
        ("incoming", {("桥", "根"), ("前", "根")}, {("源", "前", "根")}),
    ]:
        graph = ok(ask(client, direction=direction), repo, direction)
        assert graph["entity"] == "根" and graph["truncated"] is False
        edges = [(e["subject"], e["object"]) for e in graph["edges"]]
        expected = direct | {(a,b) for a,b,c in hops} | {(b,c) for a,b,c in hops}
        assert set(edges) == expected and len(edges) == len(expected)
        paths = [(edges[i], edges[j]) for i,j in graph["paths"]]
        assert paths == [((a,b), (b,c)) for a,b,c in hops]
        wire[direction] = graph
    empty = ok(ask(client, entity="桥外"), repo, "outgoing")
    assert empty["edges"] == empty["paths"] == empty["evidence"] == [] and not empty["truncated"]
    repo.rows.append(row(64, "第65块，没有声明"))
    refused = ask(client, entity="桥外")
    assert refused.status_code == 422 and refused.json() == {"error": {"code": "relation_scope_limit"}}
    Path(__file__).with_name("reviewer-wire.json").write_text(json.dumps(wire, ensure_ascii=False, indent=2) + "\n")


def test_direct_priority_and_independent_caps(system):
    repo, client = system
    # Earlier source provides second hops; later source holds every direct edge.
    repo.rows = [row(0, "".join(fact("桥", f"终{i}") for i in range(3))),
                 row(1, fact("根", "桥") * 4)]
    graph = ok(ask(client), repo, "outgoing")
    assert len(graph["paths"]) == 12 and not graph["truncated"]
    repo.rows[0] = row(0, repo.rows[0]["text"] + fact("桥", "溢出"))
    graph = ok(ask(client), repo, "outgoing")
    assert len(graph["paths"]) == 12 and graph["truncated"]
    repo.rows[1] = row(1, "".join(fact("根", target) for target in ["桥", *map(str, range(15))]))
    graph = ok(ask(client), repo, "outgoing")
    assert len(graph["edges"]) == 16 and graph["paths"] == [] and graph["truncated"]
    assert all(e["subject"] == "根" for e in graph["edges"])
    repo.rows = repo.rows[1:]
    assert not ok(ask(client), repo, "outgoing")["truncated"]


def test_delivery_faults_and_request_scope(system):
    repo, client = system
    repo.rows = [row(1, fact("根", "旧正文"))]
    for fault, status in [("unready",409), ("generation",409), ("aba",409), ("removed",409),
                          ("purged",410), ("expired",503)]:
        repo.fault = fault
        response = ask(client)
        assert response.status_code == status, (fault, response.text)
        assert set(response.json()) == {"error"} and "旧正文" not in response.text
        assert not repo.live
        if fault != "unready":
            assert repo.events[-1] == "release"
    repo.fault = ""
    for body in [dict(entity="根", direction="outgoing", owner_id="foreign"),
                 dict(entity="\uFEFF根", direction="outgoing")]:
        assert client.post(URL, json=body).status_code == 422

    # Same source label and entity across owners/topics. Old version still has a physical
    # embedding after replacement, then a logical deletion removes even the new version.
    with sqlite3.connect(":memory:", check_same_thread=False) as db:
        repo.database = db
        db.row_factory = sqlite3.Row
        db.create_collation("C", lambda a, b: (a > b) - (a < b))
        db.executescript("""
            ATTACH DATABASE ':memory:' AS vka_vector;
            CREATE TABLE vka_vector.sources(owner_id,scope_id,source_id,current_version_id,deleted);
            CREATE TABLE vka_vector.versions(version_id,owner_id,scope_id,source_id,version_sha256);
            CREATE TABLE vka_vector.chunks(chunk_id,version_id,key,text,start_offset,end_offset,chunker_id,ordinal);
            CREATE TABLE vka_vector.synthetic_generation(chunk_id);
        """)
        for vid, owner, topic, label in [
            (1,OWNER,TOPIC,"旧"), (2,OWNER,TOPIC,"新"),
            (3,"foreign",TOPIC,"他人"), (4,OWNER,"topic-b","他题")
        ]:
            r = row(vid, fact("根", label))
            if vid != 2:
                db.execute("INSERT INTO vka_vector.sources VALUES (?,?,?,?,0)", (owner, topic, "shared", vid))
            db.execute("INSERT INTO vka_vector.versions VALUES (?,?,?,?,?)",
                       (vid,owner,topic,"shared",r["version_sha256"]))
            db.execute("INSERT INTO vka_vector.chunks VALUES (?,?,?, ?,0,?,?,0)",
                       (r["chunk_id"],vid,str(vid),r["text"],r["end"],r["chunker"]))
            db.execute("INSERT INTO vka_vector.synthetic_generation VALUES (?)", (r["chunk_id"],))
        for version, deleted, expected in [(1,0,["旧"]), (2,0,["新"]), (2,1,[])]:
            db.execute("UPDATE vka_vector.sources SET current_version_id=?,deleted=? WHERE owner_id=? AND scope_id=?",
                       (version,deleted,OWNER,TOPIC))
            repo.snapshot["data_revision"] += 1
            reply = ask(client)
            assert reply.status_code == 200, reply.text
            graph = reply.json()
            assert graph["snapshot"] == repo.snapshot
            assert [e["object"] for e in graph["edges"]] == expected
            assert [r["text"] for r in graph["evidence"]] == [fact("根", name) for name in expected]
            assert not repo.live
