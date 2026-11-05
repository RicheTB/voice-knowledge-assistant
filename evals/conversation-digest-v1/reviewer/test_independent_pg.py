"""Independent public-repository probes. All texts and owners are synthetic."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import psycopg
import pytest
from vka_core.chat_store import ChatRepository
from vka_core.index_lifecycle import IndexRepository


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode())


@pytest.fixture
def store(pg_dsn):
    IndexRepository(pg_dsn).migrate()
    repo = ChatRepository(pg_dsn)
    repo.migrate()
    with psycopg.connect(pg_dsn) as conn:
        conn.execute("INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES ('reviewer','digest')")
    cid = str(uuid4())
    repo.create_conversation('reviewer', 'digest', cid, 'Independent synthetic audit')
    return repo, cid, pg_dsn


def add(store, question, answer, *, revision=0, snapshot=None, state='succeeded'):
    repo, cid, _ = store
    started = repo.begin('reviewer', 'digest', cid, str(uuid4()), question, str(uuid4()))
    rid, token = started['response']['response_id'], started['token']
    if state == 'failed':
        assert repo.fail('reviewer', 'digest', rid, token, 'review_failure')
    elif state == 'cancelled':
        assert repo.cancel('reviewer', 'digest', rid)
    elif state == 'succeeded':
        result = dict(status='insufficient_evidence', answer=answer, citations=[],
                      context_revision=revision, snapshot=snapshot, context_limited=False,
                      usage={'input_tokens': 0, 'output_tokens': 0}, model_id=None)
        assert repo.finish('reviewer', 'digest', rid, token, result, snapshot, revision)
    return rid


def audit(store):
    with psycopg.connect(store[2]) as conn:
        return conn.execute('SELECT row_to_json(m) FROM vka_chat.messages m ORDER BY seq').fetchall()


def context(store):
    return store[0].context('reviewer', 'digest', store[1])


def test_complete_context_summary_obeys_6000_bytes(store):
    # Mixed-width text fills the wire budget closely enough to expose envelope overhead.
    for i in range(18):
        add(store, '中' * 160, '中' * 140 + '😀' * 100)
    before = audit(store)
    summary = context(store)['summary']
    wire = {k: summary[k] for k in ('kind', 'entries')}
    print('FULL_SUMMARY_BYTES', size(summary), 'WIRE_BYTES', size(wire),
          'TEXT_CHARS', sum(len(x['question']) + len(x['answer']) for x in summary['entries']))
    assert audit(store) == before
    assert size(summary) <= 6000


def test_success_pairs_revision_fence_and_audit_survive_restart(store):
    good = []
    for i in range(25):
        good.append(add(store, f'old-question-{i}', f'old-answer-{i}'))
        if i % 4 == 0:
            add(store, f'failed-question-{i}', '', state='failed')
            add(store, f'cancelled-question-{i}', '', state='cancelled')
    pending = add(store, 'pending-audit-only', '', state='running')
    expected = context(store)
    assert [e['response_id'] for e in expected['summary']['entries']] == good[-18:-6]
    assert {m['response_id'] for m in expected['messages']} == set(good[-6:])
    before = audit(store)
    root = Path(os.environ['PGTEST_CLUSTER_ROOT']).resolve()
    assert root.parent == Path('/private/tmp') and root.name.startswith('vka-pg-')
    assert (root / 'DEV002_TEST_CLUSTER').is_file()
    subprocess.run(['pg_ctl', '-D', str(root / 'data'), '-m', 'fast', '-w',
                    'restart', '-l', str(root / 'postgres.log')], check=True, capture_output=True)
    assert ChatRepository(store[2]).context('reviewer', 'digest', store[1]) == expected
    assert audit(store) == before
    assert store[0].cancel('reviewer', 'digest', pending)
    for version, value in enumerate(['obsolete', 'corrected', None], 1):
        if value is None:
            store[0].delete_memory('reviewer', 'digest', 'fact', 2)
        else:
            store[0].put_memory('reviewer', 'digest', 'fact', value, version - 1)
        current = context(store)
        assert current['messages'] == [] and 'summary' not in current
        assert current['revision'] == version and current['context_limited'] is True
        ids = [add(store, f'rev-{version}-q-{i}', f'rev-{version}-a-{i}', revision=version)
               for i in range(8)]
        current = context(store)
        assert [e['response_id'] for e in current['summary']['entries']] == ids[:2]
        assert audit(store)[:len(before)] == before
    print('AUDIT_SHA256', hashlib.sha256(json.dumps(audit(store), sort_keys=True).encode()).hexdigest())
