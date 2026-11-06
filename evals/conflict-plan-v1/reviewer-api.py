"""Offline ASGI challenge. Use production SQL filters with a single-process SQLite adapter."""
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID
import json
import sqlite3

from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_core.chat_contracts import conflict_answer
from vka_core.config import Settings
from vka_core.source_jobs import supplement_spec


RID = '22345678-1234-4234-8234-123456789012'
CID = '12345678-1234-4234-8234-123456789012'
GEN = '32345678-1234-4234-8234-123456789012'
TOPIC = 'topic-a'
TOKEN = 'synthetic-review-local_' * 2
DATE = '2026-11-06T00:00:00+00:00'
IDS = ['a' * 128, 'b' * 128]
CITES = [dict(chunk_id=s[0] * 64, version_sha256='f' * 64, source_id=s, quote=q,
              start=5, end=5 + len(q)) for s, q in zip(IDS, ['提前七天', '提前三天'])]
RESULT = dict(status='conflicting_evidence', answer=conflict_answer(CITES), citations=CITES,
              snapshot=dict(generation_id=GEN, index_revision=1, data_revision=2),
              context_revision=3, context_limited=False, model_id='deepseek-flash',
              evidence_assessment=dict(outcome='possible_conflict', provided_count=2),
              usage=dict(input_tokens=80, output_tokens=30))
PATH = f'/v1/topics/{TOPIC}/responses/{RID}/supplement-plan'


def unpack(cursor, values):
    row = dict(zip([c[0] for c in cursor.description], values))
    for key in ('created_at', 'updated_at', 'now', 'expires_at'):
        if key in row:
            row[key] = datetime.fromisoformat(row[key])
    if row.get('result'):
        row['result'] = json.loads(row['result'])
    return row


class Ledger:
    def __init__(self):
        db = self.db = sqlite3.connect(':memory:', check_same_thread=False)
        db.row_factory = unpack
        for name in ('chat', 'billing', 'vector'):
            db.execute(f"attach ':memory:' as vka_{name}")
        db.create_function('pg_advisory_xact_lock', 1, lambda _: None)
        db.create_function('clock_timestamp', 0, lambda: DATE)
        db.executescript("""
        create table vka_chat.owner_context(owner_id text primary key, revision integer default 0);
        create table vka_vector.scopes(owner_id, scope_id, privacy_purged, active_generation_id,
            index_revision, data_revision);
        create table vka_chat.conversations(owner_id, topic_id, conversation_id, deleted);
        create table vka_chat.responses(owner_id, topic_id, conversation_id, response_id, state,
            question, result, error_code, created_at, updated_at, batch_seq, stream_seq);
        create table vka_billing.operations(owner_id, topic_id, response_id, state, grant_version);
        create table vka_billing.grants(owner_id, topic_id, version, active, expires_at);
        """)
        db.execute("insert into vka_chat.owner_context values('local',3)")
        for owner, topic in [('local', TOPIC), ('other', TOPIC), ('local', 'topic-b')]:
            db.execute('insert into vka_vector.scopes values(?,?,0,?,1,2)', (owner, topic, GEN))
        db.execute('insert into vka_chat.conversations values(?,?,?,0)', ('local', TOPIC, CID))
        db.execute('insert into vka_chat.responses values(?,?,?,?,?,?,?,?,?,?,1,3)',
                   ('local', TOPIC, CID, RID, 'succeeded', '预约提前几天？',
                    json.dumps(RESULT), None, DATE, DATE))
        db.execute('insert into vka_billing.operations values(?,?,?,?,1)',
                   ('local', TOPIC, RID, 'settled'))
        db.execute('insert into vka_billing.grants values(?,?,1,1,?)',
                   ('local', TOPIC, '2099-01-01T00:00:00+00:00'))

    def execute(self, sql, args=()):
        # The real PG transaction/locking semantics are outside this challenge.
        sql = sql.removesuffix(' FOR UPDATE OF r').removesuffix(' FOR UPDATE')
        args = tuple(str(x) if isinstance(x, UUID) else x for x in args)
        assert sql.startswith(('SELECT ', 'INSERT INTO vka_chat.owner_context')), sql
        return self.db.execute(sql.replace('%s', '?'), args)


connection_attempts = []


def forbidden(*args, **kwargs):
    connection_attempts.append('connect')
    raise AssertionError('unexpected disk database or network connect')


def review():
    ledger = Ledger()
    db = ledger.db
    app = create_app(Settings(api_search_enabled=True, api_chat_enabled=True,
                              api_sources_enabled=True, api_imports_enabled=True,
                              database_url='host=/synthetic-disabled dbname=review user=review',
                              search_model_root='/synthetic/models', search_assets='/synthetic/assets',
                              api_token=TOKEN))
    app.state.chat_streams._transaction = lambda: nullcontext(ledger)
    client = TestClient(app, base_url='http://127.0.0.1:8000', client=('127.0.0.1', 1234),
                        headers={'Authorization': f'Bearer {TOKEN}'})
    def read(path=PATH, **kwargs):
        changes = db.total_changes
        reply = client.get(path, **kwargs)
        assert db.total_changes == changes, 'reader mutated existing ledger'
        assert reply.headers['cache-control'] == 'no-store'
        return reply

    def reject(name, code, status=409, **kwargs):
        reply = read(**kwargs)
        assert (reply.status_code, reply.json()) == (status, {'error': {'code': code}}), reply.text
        print(f'{name}: {status} {code}')

    corpus = {}
    for name, question in [('normal', '预约提前几天？'), ('astral', '😀' * 2000),
                           ('newline', '预约\n提前几天？'), ('tab', '预约\t提前几天？'),
                           ('c1_saved', '预约\u0085提前几天？')]:
        db.execute('update vka_chat.responses set question=?', (question,))
        reply = read()
        assert reply.status_code == 200, reply.text
        plan = reply.json()
        assert set(plan) == {'response', 'steps'} and plan['response']['question'] == question
        assert [s['kind'] for s in plan['steps']] == ['effective_date', 'applicability']
        for step in plan['steps']:
            draft = step['question']
            assert set(step) == {'kind', 'question'} and all(s in draft for s in IDS)
            assert (question in draft) == (name == 'normal')
            assert '://' not in draft and len(draft) <= 2000
            _, spec = supplement_spec(['https://example.org/review'], question=draft,
                                      gap_kind='conflicting_evidence', request_limit=1, run_seconds=30)
            assert spec['question'] == draft
        corpus[name] = plan
        print(f'{name}: 200, both drafts accepted by supplement_spec')

    reject('token', 'unauthorized', 401, headers={'Authorization': 'Bearer synthetic-wrong'})
    reject('owner query', 'invalid_query', 400, path=PATH+'?owner_id=other')
    reject('other existing topic', 'not_found', 404, path=PATH.replace(TOPIC, 'topic-b'))
    db.execute("update vka_chat.responses set owner_id='other'")
    db.execute("update vka_chat.conversations set owner_id='other'")
    reject('foreign response, same topic', 'not_found', 404)
    db.execute("update vka_chat.responses set owner_id='local'")
    db.execute("update vka_chat.conversations set owner_id='local'")
    for name, mutate, undo, error in [
        ('source', 'update vka_vector.scopes set data_revision=3', 'update vka_vector.scopes set data_revision=2', 'snapshot_changed'),
        ('memory', 'update vka_chat.owner_context set revision=4', 'update vka_chat.owner_context set revision=3', 'context_changed'),
        ('model grant', 'update vka_billing.grants set active=0', 'update vka_billing.grants set active=1', 'authorization_changed'),
    ]:
        db.execute(mutate)
        reject(name, error)
        db.execute(undo)
    for status in ('answered', 'insufficient_evidence'):
        old = dict(RESULT, status=status, answer='历史答复', citations=CITES if status == 'answered' else [])
        del old['evidence_assessment']
        db.execute('update vka_chat.responses set result=?', (json.dumps(old),))
        reject(status+' without assessment', 'plan_unavailable')
    for state in ('running', 'failed', 'cancelled'):
        db.execute('update vka_chat.responses set state=?, result=null', (state,))
        reject(state, 'plan_unavailable')
    Path(__file__).with_name('reviewer-wire.json').write_text(json.dumps(corpus, ensure_ascii=False))
    assert connection_attempts == [], 'an external connection was attempted'
    client.close()
    db.close()


if __name__ == '__main__':
    with patch('psycopg.connect', forbidden), patch('socket.socket.connect', forbidden):
        review()
