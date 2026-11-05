"""DEV014 F fix regressions; reuse repository pg_dsn, no network/model calls.

Self-contained for incorporation into tests/integration. Real PG time/delays and
transactions; only embedding vectors are synthetic. Do not remove the final-SQL
injection or replace the original guards with mocked acceptance/rejection.
"""

import hashlib
from datetime import UTC, datetime

import psycopg
import pytest
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceRepository
from vka_core.workspace import WorkspaceRepository


def query(dsn, statement, parameters=()):
    with psycopg.connect(dsn) as conn:
        return conn.execute(statement, parameters).fetchall()


@pytest.fixture
def fix_repo(pg_dsn):
    repo = SourceRepository(pg_dsn)
    repo.migrate()
    WorkspaceRepository(pg_dsn).create_topic("owner", "topic", "Synthetic review")
    return repo


def prepare_network(repo, dsn):
    repo.set_policy(
        "owner", "topic", mode="progressive", allowed_hosts=["example.org"], ttl_seconds=600
    )
    repo.submit_urls(
        "owner", "topic", [{"source_id": "web", "url": "https://example.org/a"}], "network"
    )
    parent = repo.claim_source("collector")
    repo.admit_request(parent["id"], parent["lease_token"], "https://example.org/a")
    raw = b"<p>Independent clock review.</p>"
    repo.store_result(
        parent["id"],
        parent["lease_token"],
        "web",
        raw,
        extract_source(raw, "text/html"),
        original_uri="https://example.org/a",
        resolved_uri="https://example.org/a",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    prepared = repo.prepare_index(parent["id"], parent["lease_token"])
    assert prepared["phase"] == "index_queued"
    imports = ImportRepository(dsn)
    child = imports.claim_import("indexer")
    return parent, child, imports, raw


@pytest.mark.parametrize("injection", ["after_public", "inside_last_sql"])
def test_source_grant_expiry_rolls_back_entire_publication(
    fix_repo, pg_dsn, monkeypatch, injection
):
    parent, child, imports, raw = prepare_network(fix_repo, pg_dsn)
    versions_before = query(
        pg_dsn, "SELECT data_revision,index_revision,active_generation_id FROM vka_vector.scopes"
    )
    grant_before = query(pg_dsn, "SELECT expires_at FROM vka_source.policies")
    original_public, original_live = imports._public, imports._live
    calls = 0
    injected = False

    def start_expiry_after_public(conn, row):
        receipt = original_public(conn, row)
        # Retain the original red probe's post-_public expiry mutation.
        conn.execute(
            "UPDATE vka_source.policies SET expires_at=clock_timestamp()+interval '0.25 second'"
        )
        return receipt

    class SlowFinalSQL:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, statement, parameters):
            assert statement == "SELECT clock_timestamp()<%s AND clock_timestamp()<%s AS live"
            return self.conn.execute(statement + " FROM pg_sleep(1.0)", parameters)

    def delayed_live(conn, row, token):
        nonlocal calls, injected
        calls += 1
        if calls == 2:
            injected = True
            if injection == "after_public":
                conn.execute("SELECT pg_sleep(0.5)")
            else:
                return original_live(SlowFinalSQL(conn), row, token)
        return original_live(conn, row, token)

    monkeypatch.setattr(imports, "_live", delayed_live)
    if injection == "after_public":
        monkeypatch.setattr(imports, "_public", start_expiry_after_public)
    else:
        query(
            pg_dsn,
            "UPDATE vka_source.policies SET expires_at=clock_timestamp()+interval '0.5 second' "
            "RETURNING revision",
        )
    with pytest.raises(ImportJobError, match="lease_lost"):
        imports.publish(child["id"], child["lease_token"], [[1.0] + [0.0] * 1023])
    assert calls == 2 and injected, "The real final lease SQL must execute the delay"
    assert query(pg_dsn, "SELECT count(*) FROM vka_vector.sources") == [(0,)]
    assert query(pg_dsn, "SELECT count(*) FROM vka_vector.versions") == [(0,)]
    assert query(pg_dsn, "SELECT count(*) FROM vka_vector.generations") == [(0,)]
    assert (
        query(
            pg_dsn,
            "SELECT data_revision,index_revision,active_generation_id FROM vka_vector.scopes",
        )
        == versions_before
    )
    assert query(
        pg_dsn, "SELECT state,lease_token FROM vka_queue.tasks WHERE id=%s", (child["id"],)
    ) == [("running", child["lease_token"])]
    assert query(
        pg_dsn,
        "SELECT payload IS NOT NULL,result_generation_id,result_index_revision "
        "FROM vka_queue.import_jobs WHERE task_id=%s",
        (child["id"],),
    ) == [(True, None, None)]
    assert query(
        pg_dsn,
        "SELECT count(*) FROM vka_queue.events WHERE task_id=%s AND state='succeeded'",
        (child["id"],),
    ) == [(0,)]
    assert query(
        pg_dsn, "SELECT result_import_id FROM vka_source.runs WHERE task_id=%s", (parent["id"],)
    ) == [(child["id"],)]
    assert query(pg_dsn, "SELECT raw FROM vka_source.artifacts") == [(raw,)]
    if injection == "after_public":
        # The injected policy update was in the rejected publication transaction too.
        assert query(pg_dsn, "SELECT expires_at FROM vka_source.policies") == grant_before
    else:
        assert query(pg_dsn, "SELECT expires_at<clock_timestamp() FROM vka_source.policies") == [
            (True,)
        ]


def test_source_leading_bom_has_one_canonical_version_and_exact_raw(fix_repo, pg_dsn):
    raw = b"<p>&#xfeff;Accepted HTML source.</p>"
    extracted = extract_source(raw, "text/html")
    assert extracted["text"] == "\ufeffAccepted HTML source."
    expected_text = "Accepted HTML source."
    expected_version = hashlib.sha256(expected_text.encode()).hexdigest()
    raw_hash = hashlib.sha256(raw).hexdigest()
    fix_repo.submit_upload("owner", "topic", "html", raw, "text/html", "html")
    parent = fix_repo.claim_source("collector")
    fix_repo.store_result(
        parent["id"],
        parent["lease_token"],
        "html",
        raw,
        extracted,
        original_uri="upload:html",
        resolved_uri="upload:html",
        fetched_at=datetime.now(UTC).isoformat(),
    )
    assert query(
        pg_dsn, "SELECT raw_sha256,version_sha256,extracted_text FROM vka_source.items"
    ) == [(raw_hash, expected_version, expected_text)]
    prepared = fix_repo.prepare_index(parent["id"], parent["lease_token"])
    assert prepared["index"]["inputs"][0]["version_sha256"] == expected_version
    imports = ImportRepository(pg_dsn)
    child = imports.claim_import("indexer")
    documents = imports.payload(child["id"], child["lease_token"])["documents"]
    assert documents[0]["normalized_text"] == expected_text
    assert documents[0]["raw_sha256"] == expected_version != raw_hash
    result = imports.publish(child["id"], child["lease_token"], [[1.0] + [0.0] * 1023])
    assert result["result_current"]
    provenance = fix_repo.provenance("owner", "topic", "html", expected_version)
    assert provenance is not None
    assert provenance["version_sha256"] == expected_version
    assert provenance["raw_sha256"] == raw_hash and provenance["raw_size"] == len(raw)
    assert provenance["original_uri"] == provenance["resolved_uri"] == "upload:html"
    assert provenance["parser_version"] == extracted["parser_version"]
    assert query(pg_dsn, "SELECT raw FROM vka_source.artifacts") == [(raw,)]
