"""Content erasure in an owned scratch PG; no real user data or provider."""

from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from vka_core.chat_store import ChatRepository
from vka_core.import_jobs import documents_from_bytes
from vka_core.knowledge import KnowledgeProposalRepository
from vka_core.privacy import PrivacyRepository, canonical_hash
from vka_core.vector_store import TopicPurged
from vka_core.workspace import WorkspaceError


def setup(dsn):
    p = PrivacyRepository(dsn)
    p.migrate()
    p.create_topic("owner", "topic", "Synthetic private topic")
    docs = documents_from_bytes(
        [
            {
                "source_id": "secret",
                "raw": "Synthetic content for erasure\n【关系：甲｜属于｜乙】".encode(),
            }
        ]
    )
    p.submit("owner", "topic", docs, "seed")
    task = p.claim_import("worker")
    p.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023])
    chat = ChatRepository(dsn)
    conversation = str(uuid4())
    chat.create_conversation("owner", "topic", conversation, "Synthetic private title")
    return p, chat, conversation


def test_topic_purge_clears_text_and_seals_topic(pg_dsn):
    p, chat, cid = setup(pg_dsn)
    with psycopg.connect(pg_dsn) as c:
        assert c.execute("SELECT count(*) FROM vka_vector.relation_facts").fetchone() == (1,)
    preview = p.preview("owner", "topic")
    key = str(uuid4())
    receipt = p.purge("owner", "topic", key, preview["confirmation_sha256"], "topic", True)
    assert receipt["state"] == "purged" and receipt["backup_cleanup_required"]
    assert p.purge("owner", "topic", key, preview["confirmation_sha256"], "topic", True) == receipt
    assert p.get_purge("owner", "topic", key) == receipt
    with psycopg.connect(pg_dsn) as c:
        for table in (
            "sources",
            "versions",
            "chunks",
            "generations",
            "reader_leases",
            "relation_facts",
        ):
            assert c.execute(f"SELECT count(*) FROM vka_vector.{table}").fetchone() == (0,)
        assert c.execute("SELECT title,deleted FROM vka_chat.conversations").fetchone() == (
            "",
            True,
        )
        assert c.execute("SELECT privacy_purged FROM vka_vector.scopes").fetchone() == (True,)
    with pytest.raises(TopicPurged):
        p.create_topic("owner", "topic", "attempted resurrection")
    with pytest.raises(TopicPurged):
        chat.create_conversation("owner", "topic", str(uuid4()), "late")
    manifest = p.manifest("owner", "topic")
    digest = manifest.pop("manifest_sha256")
    assert digest == canonical_hash(manifest)
    assert p.preview("owner", "topic")["purged"] is True


def test_topic_purge_preserves_another_topics_index_with_the_same_source_id(pg_dsn):
    p, _, _ = setup(pg_dsn)
    with psycopg.connect(pg_dsn) as conn:
        server_version_num = int(conn.execute("SHOW server_version_num").fetchone()[0])
    assert 170000 <= server_version_num < 180000

    p.create_topic("owner", "other", "Synthetic retained topic")
    retained = documents_from_bytes(
        [{"source_id": "secret", "raw": b"Synthetic other topic indexed content"}]
    )
    p.submit("owner", "other", retained, "other-seed")
    task = p.claim_import("other-worker")
    assert task is not None
    p.publish(task["id"], task["lease_token"], [[1.0] + [0.0] * 1023])
    with psycopg.connect(pg_dsn) as conn:
        target_physical_table = conn.execute(
            "SELECT physical_table FROM vka_vector.generations "
            "WHERE owner_id='owner' AND scope_id='topic'"
        ).fetchone()[0]
        physical_table = conn.execute(
            "SELECT physical_table FROM vka_vector.generations "
            "WHERE owner_id='owner' AND scope_id='other'"
        ).fetchone()[0]

    preview = p.preview("owner", "topic")
    p.purge("owner", "topic", str(uuid4()), preview["confirmation_sha256"], "topic", True)

    with psycopg.connect(pg_dsn) as conn:
        for table in (
            "sources",
            "versions",
            "generations",
            "reader_leases",
            "relation_facts",
        ):
            assert (
                conn.execute(
                    f"SELECT count(*) FROM vka_vector.{table} WHERE owner_id=%s AND scope_id=%s",
                    ("owner", "topic"),
                ).fetchone()[0]
                == 0
            ), table
        assert (
            conn.execute(
                "SELECT count(*) FROM vka_vector.chunks c "
                "JOIN vka_vector.versions v USING(version_id) "
                "WHERE v.owner_id='owner' AND v.scope_id='topic'"
            ).fetchone()[0]
            == 0
        )
        assert conn.execute(
            "SELECT privacy_purged FROM vka_vector.scopes "
            "WHERE owner_id='owner' AND scope_id='topic'"
        ).fetchone() == (True,)
        assert conn.execute(
            "SELECT deleted FROM vka_vector.sources WHERE owner_id='owner' AND scope_id='other' "
            "AND source_id='secret'"
        ).fetchone() == (False,)
        assert (
            conn.execute(
                "SELECT normalized_text FROM vka_vector.versions "
                "WHERE owner_id='owner' AND scope_id='other' AND source_id='secret'"
            ).fetchone()[0]
            == "Synthetic other topic indexed content"
        )
        assert conn.execute(
            "SELECT physical_table FROM vka_vector.generations "
            "WHERE owner_id='owner' AND scope_id='other'"
        ).fetchone() == (physical_table,)
        assert (
            conn.execute(
                "SELECT count(*) FROM vka_vector.chunks c "
                "JOIN vka_vector.versions v USING(version_id) "
                "WHERE v.owner_id='owner' AND v.scope_id='other' AND v.source_id='secret'"
            ).fetchone()[0]
            > 0
        )
        assert (
            conn.execute("SELECT to_regclass(%s)", ("vka_vector." + physical_table,)).fetchone()[0]
            is not None
        )
        assert (
            conn.execute(
                "SELECT to_regclass(%s)", ("vka_vector." + target_physical_table,)
            ).fetchone()[0]
            is None
        )
        assert (
            conn.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE chunk_id IS NOT NULL").format(
                    sql.Identifier("vka_vector", physical_table)
                )
            ).fetchone()[0]
            > 0
        )
    retained_preview = p.preview("owner", "other")
    assert retained_preview["purged"] is False
    assert retained_preview["counts"]["sources"] == 1


def test_topic_purge_requires_exact_confirmation_and_preview(pg_dsn):
    p, _, _ = setup(pg_dsn)
    key = str(uuid4())
    preview = p.preview("owner", "topic")
    with pytest.raises(ValueError):
        p.purge("owner", "topic", key, preview["confirmation_sha256"], "other", True)
    with pytest.raises(ValueError):
        p.purge("owner", "topic", key, preview["confirmation_sha256"], "topic", False)
    with pytest.raises(WorkspaceError, match="version_conflict"):
        p.purge("owner", "topic", key, "a" * 64, "topic", True)
    assert not p.preview("owner", "topic")["purged"]


def test_topic_purge_catalogue_pages_past_closed_topics(pg_dsn):
    p, _, _ = setup(pg_dsn)
    # Model many historical deletion tombstones without redundant purge calls.
    with psycopg.connect(pg_dsn) as conn:
        for number in range(55):
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id,privacy_purged) "
                "VALUES ('owner',%s,true)",
                (f"closed-{number:03d}",),
            )
        for number in range(51):
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES ('owner',%s)",
                (f"live-{number:03d}",),
            )
    first = p.topics("owner")
    assert len(first["topics"]) == 50 and first["next_after"] == "live-049"
    second = p.topics("owner", first["next_after"])
    assert [t["topic_id"] for t in second["topics"]] == ["live-050", "topic"]
    assert second["next_after"] is None


def test_topic_purge_backup_replay_erases_restored_content(pg_dsn):
    import subprocess
    from pathlib import Path

    p, _, _ = setup(pg_dsn)
    proposals = KnowledgeProposalRepository(pg_dsn)
    assert proposals.import_current_relations("owner", "topic")["created_count"] == 1
    before_backup = proposals.list_proposals("owner", "topic")["proposals"]
    assert len(before_backup) == 1
    assert before_backup[0]["quote"] == "【关系：甲｜属于｜乙】"
    binaries = Path("/opt/homebrew/opt/postgresql@17/bin")
    backup = subprocess.check_output(
        [str(binaries / "pg_dump"), "--dbname", pg_dsn, "--format=custom"], timeout=30
    )
    preview = p.preview("owner", "topic")
    key = str(uuid4())
    receipt = p.purge("owner", "topic", key, preview["confirmation_sha256"], "topic", True)
    manifest = p.manifest("owner", "topic")
    # pg_dsn belongs solely to the per-test scratch database, never a user DB.
    subprocess.run(
        [
            str(binaries / "pg_restore"),
            "--dbname",
            pg_dsn,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--exit-on-error",
        ],
        input=backup,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    restored_proposals = proposals.list_proposals("owner", "topic")["proposals"]
    assert restored_proposals == before_backup
    assert p.preview("owner", "topic")["counts"]["sources"] == 1
    changed = manifest | {"instance_id": str(uuid4())}
    changed["manifest_sha256"] = canonical_hash(
        {k: v for k, v in changed.items() if k != "manifest_sha256"}
    )
    with pytest.raises(WorkspaceError, match="instance_conflict"):
        p.replay("owner", changed, changed["instance_id"], "topic", True)
    with pytest.raises(ValueError):
        p.replay(
            "owner",
            manifest | {"manifest_sha256": "f" * 64},
            manifest["instance_id"],
            "topic",
            True,
        )
    assert not p.preview("owner", "topic")["purged"]
    assert p.replay("owner", manifest, manifest["instance_id"], "topic", True) == receipt
    assert p.replay("owner", manifest, manifest["instance_id"], "topic", True) == receipt
    assert p.preview("owner", "topic")["counts"]["sources"] == 0
    assert p.preview("owner", "topic")["counts"]["knowledge_proposals"] == 0
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_chat.knowledge_proposals").fetchone() == (0,)
    with pytest.raises(TopicPurged):
        proposals.list_proposals("owner", "topic")
    assert p.manifest("owner", "topic") == manifest
