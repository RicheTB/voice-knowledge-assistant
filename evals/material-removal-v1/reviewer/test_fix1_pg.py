"""Independent fix and migration probes; synthetic owned scratch database only."""
from datetime import UTC, datetime
from hashlib import sha256
from importlib.resources import files
from uuid import uuid4

import psycopg
import pytest

from vka_core.chat_store import ChatError, ChatRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceRepository
from test_review_pg import setup_repo


def test_old_queue_upgrade_twice_preserves_old_data_and_tombstone(pg_dsn):
    IndexRepository(pg_dsn).migrate()
    resources = sorted(files('vka_core').joinpath('sql').iterdir(), key=lambda p: p.name)
    with psycopg.connect(pg_dsn) as conn:
        conn.execute('CREATE SCHEMA vka_queue')
        conn.execute('CREATE TABLE vka_queue.migrations(version text PRIMARY KEY, checksum text NOT NULL)')
        for p in resources:
            if p.name.endswith('.sql') and p.name < '005':
                sql = p.read_text(encoding='utf-8')
                conn.execute(sql)
                conn.execute('INSERT INTO vka_queue.migrations VALUES (%s,%s)', (p.name, sha256(sql.encode()).hexdigest()))
    repo = WorkspaceRepository(pg_dsn)
    repo.create_topic('owner', 'topic', 'legacy')
    from vka_core.import_jobs import documents_from_bytes
    docs = documents_from_bytes([{'source_id': 'a', 'raw': b'old a'}, {'source_id': 'b', 'raw': b'old b'}])
    key = repo._removal_key('owner', 'topic', 'a', docs[0]['version_sha256'])
    old = repo.submit('owner', 'topic', docs, key)
    claim = repo.claim_import('old-worker')
    repo.publish(claim['id'], claim['lease_token'], [[1.0] + [0.0] * 1023] * 2)
    # An old logical tombstone has no 005 mapping, even if its key is occupied.
    IndexRepository(pg_dsn).delete_source('owner', 'topic', 'a')
    repo.migrate()
    repo.migrate()
    recovered = repo.source_removal('owner', 'topic', 'a', docs[0]['version_sha256'])
    assert recovered['removed'] and recovered['index_state'] == 'rebuild_required' and recovered['index'] is None
    assert repo.remove_source('owner', 'topic', 'a', docs[0]['version_sha256']) == recovered
    assert repo.get_import('owner', 'topic', old['task_id'])['state'] == 'succeeded'
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_queue.migrations WHERE version='005_source_removals.sql'").fetchone() == (1,)
        assert conn.execute('SELECT count(*) FROM vka_queue.source_removals').fetchone() == (0,)
        assert conn.execute("SELECT deleted FROM vka_vector.sources WHERE source_id='a'").fetchone() == (True,)


def test_collision_recovery_and_replay_never_adopt_user_job(pg_dsn):
    from vka_core.import_jobs import documents_from_bytes
    docs = documents_from_bytes([{'source_id': 'a', 'raw': b'first synthetic document'}, {'source_id': 'b', 'raw': b'second synthetic document'}])
    key = WorkspaceRepository._removal_key('owner', 'topic', 'a', docs[0]['version_sha256'])
    repo, docs = setup_repo(pg_dsn, key)
    v = docs[0]['version_sha256']
    for operation in (repo.remove_source, repo.source_removal, repo.remove_source):
        result = operation('owner', 'topic', 'a', v)
        assert result['removed'] and result['index_state'] == 'rebuild_required' and result['index'] is None
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute('SELECT task_id FROM vka_queue.source_removals').fetchone() == (None,)
        assert conn.execute('SELECT count(*) FROM vka_queue.import_jobs').fetchone() == (1,)


def test_late_source_store_is_fenced(pg_dsn):
    repo, docs = setup_repo(pg_dsn)
    source = SourceRepository(pg_dsn)
    source.submit_upload('owner', 'topic', 'c', b'synthetic pending', 'text/plain', 'collection')
    claim = source.claim_source('collector')
    raw = source.payload(claim['id'], claim['lease_token'])['entries'][0]['raw']
    extraction = extract_source(raw, 'text/plain')
    repo.remove_source('owner', 'topic', 'a', docs[0]['version_sha256'])
    with pytest.raises(SourceJobError, match='lease_lost'):
        source.store_result(claim['id'], claim['lease_token'], 'c', raw, extraction,
                            original_uri='upload:c', resolved_uri='upload:c', fetched_at=datetime.now(UTC).isoformat())
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_source.items WHERE source_id='c'").fetchone() == (0,)


def test_running_conversation_delete_blocks_late_finish_retains_audit(pg_dsn):
    repo, _ = setup_repo(pg_dsn)
    chat = ChatRepository(pg_dsn)
    chat.migrate()
    cid = str(uuid4())
    chat.create_conversation('owner', 'topic', cid, 'synthetic')
    context = chat.context('owner', 'topic', cid)
    started = chat.begin('owner', 'topic', cid, 'key', 'synthetic question', str(uuid4()))
    assert chat.delete_conversation('owner', 'topic', cid)
    with pytest.raises(ChatError):
        chat.history('owner', 'topic', cid)
    with psycopg.connect(pg_dsn) as conn:
        state, token, code = conn.execute('SELECT state, token, error_code FROM vka_chat.responses WHERE response_id=%s', (started['response']['response_id'],)).fetchone()
        assert (state, token, code) == ('cancelled', None, 'conversation_deleted')
        assert conn.execute('SELECT count(*) FROM vka_chat.messages WHERE conversation_id=%s', (cid,)).fetchone()[0] >= 1
    result = dict(status='insufficient_evidence', answer='synthetic late answer', citations=[], snapshot=context['snapshot'], context_revision=context['revision'], context_limited=False, model_id=None, usage={'input_tokens': 0, 'output_tokens': 0})
    with pytest.raises(ChatError, match='not_found'):
        chat.finish('owner', 'topic', started['response']['response_id'], started['token'], result, context['snapshot'], context['revision'])
    with psycopg.connect(pg_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM vka_chat.messages WHERE conversation_id=%s AND role='assistant'", (cid,)).fetchone() == (0,)
