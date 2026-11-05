"""Independent synthetic probes; only the harness-owned scratch PG is used."""
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from vka_core.import_jobs import ImportJobError, documents_from_bytes
from vka_core.workspace import WorkspaceError, WorkspaceRepository


def setup_repo(dsn, key='initial'):
    repo = WorkspaceRepository(dsn)
    repo.migrate()
    repo.create_topic('owner', 'topic', 'synthetic')
    docs = documents_from_bytes([
        {'source_id': 'a', 'raw': b'first synthetic document'},
        {'source_id': 'b', 'raw': b'second synthetic document'},
    ])
    repo.submit('owner', 'topic', docs, key)
    claim = repo.claim_import('worker')
    payload = repo.payload(claim['id'], claim['lease_token'])
    count = sum(len(doc['chunks']) for doc in payload['documents'])
    repo.publish(claim['id'], claim['lease_token'], [[1.0] + [0.0] * 1023] * count)
    return repo, docs


def test_preexisting_user_key_must_not_undo_removal(pg_dsn):
    docs = documents_from_bytes([
        {'source_id': 'a', 'raw': b'first synthetic document'},
        {'source_id': 'b', 'raw': b'second synthetic document'},
    ])
    key = WorkspaceRepository._removal_key('owner', 'topic', 'a', docs[0]['version_sha256'])
    repo, docs = setup_repo(pg_dsn, key)
    # An earlier legal user key occupies the deterministic internal namespace.
    # The rebuild must fail safely, while the requested tombstone persists.
    error = None
    try:
        result = repo.remove_source('owner', 'topic', 'a', docs[0]['version_sha256'])
    except ValueError as exc:
        error = str(exc)
        result = None
    with psycopg.connect(pg_dsn) as conn:
        deleted = conn.execute("SELECT deleted FROM vka_vector.sources WHERE scope_id='topic' AND source_id='a'").fetchone()[0]
    assert deleted, f'tombstone rolled back after rebuild error: {error}'
    assert result and result['removed'] and result['index_state'] == 'rebuild_required'
    assert repo.source_removal('owner', 'topic', 'a', docs[0]['version_sha256'])['removed']


def test_scope_and_tombstone_survive_replay_and_old_submission(pg_dsn):
    repo, docs = setup_repo(pg_dsn)
    repo.create_topic('owner', 'other', 'synthetic other')
    repo.submit('owner', 'other', docs, 'other-pending')
    version = docs[0]['version_sha256']
    with ThreadPoolExecutor(max_workers=3) as pool:
        values = list(pool.map(lambda _: repo.remove_source('owner', 'topic', 'a', version), range(3)))
    assert len({v['index']['task_id'] for v in values}) == 1
    assert repo.source_removal('owner', 'topic', 'a', version)['removed']
    with pytest.raises(ImportJobError, match='snapshot_stale'):
        repo.submit('owner', 'topic', docs, 'late')
    with pytest.raises(WorkspaceError, match='version_conflict'):
        repo.source_removal('owner', 'topic', 'a', 'f' * 64)
    with psycopg.connect(pg_dsn) as conn:
        row = conn.execute("SELECT t.state FROM vka_queue.import_jobs j JOIN vka_queue.tasks t ON t.id=j.task_id WHERE j.scope_id='other'").fetchone()
        assert row == ('queued',)
        assert conn.execute("SELECT deleted FROM vka_vector.sources WHERE scope_id='topic' AND source_id='a'").fetchone() == (True,)
        assert conn.execute("SELECT normalized_text FROM vka_vector.versions WHERE scope_id='topic' AND source_id='a'").fetchone() == ('first synthetic document',)


def test_running_import_late_publish_is_fenced(pg_dsn):
    repo, docs = setup_repo(pg_dsn)
    old = repo.submit('owner', 'topic', docs, 'pending')
    claim = repo.claim_import('worker-old')
    payload = repo.payload(claim['id'], claim['lease_token'])
    count = sum(len(d['chunks']) for d in payload['documents'])
    repo.remove_source('owner', 'topic', 'a', docs[0]['version_sha256'])
    assert repo.get_import('owner', 'topic', old['task_id'])['state'] == 'cancelled'
    with pytest.raises(ImportJobError, match='lease_lost'):
        repo.publish(claim['id'], claim['lease_token'], [[1.0] + [0.0] * 1023] * count)
    assert repo.source_removal('owner', 'topic', 'a', docs[0]['version_sha256'])['removed']
