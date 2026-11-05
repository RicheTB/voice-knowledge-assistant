"""DEV014 F: real private PG; synthetic bytes/vectors, no fetch/provider/model."""
import hashlib
import os
import subprocess
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier, Event

import psycopg
import pytest
from vka_core.import_jobs import ImportJobError, ImportRepository
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError, QueueRepository
from vka_core.source_extract import extract_source
from vka_core.source_jobs import SourceJobError, SourceRepository
from vka_core.workspace import WorkspaceRepository
from test_source_jobs_pg import repo, authorize, url_run, prepare, publish, sql, upload


def network_result(repo):
    authorize(repo)
    receipt = url_run(repo)
    task = repo.claim_source('network')
    repo.admit_request(task['id'], task['lease_token'], 'https://example.org/a')
    raw = b'<html><body>independent review fixture</body></html>'
    repo.store_result(task['id'], task['lease_token'], 'web', raw,
                      extract_source(raw, 'text/html'), original_uri='https://example.org/a',
                      resolved_uri='https://example.org/a', fetched_at=datetime.now(UTC).isoformat())
    return receipt, task


@pytest.mark.parametrize('change', ['revoke', 'expire', 'snapshot'])
def test_heartbeat_persists_explicit_failure(repo, pg_dsn, change):
    _, task = network_result(repo)
    if change == 'revoke':
        repo.set_policy('owner','topic',mode='local_only',allowed_hosts=[],ttl_seconds=0)
    elif change == 'expire':
        sql(pg_dsn,"UPDATE vka_source.policies SET expires_at=clock_timestamp()-interval '1 second' RETURNING revision")
    else:
        sql(pg_dsn,'UPDATE vka_vector.scopes SET data_revision=data_revision+1 RETURNING scope_id')
    assert repo.heartbeat(task['id'],task['lease_token']) is False
    state = repo.get_source('owner','topic',task['id'])
    assert state['state'] == 'failed'
    assert state['error_code'] == ('snapshot_stale' if change == 'snapshot' else 'authorization_required')
    assert sql(pg_dsn,'SELECT extracted_text FROM vka_source.items') == [(None,)]
    assert sql(pg_dsn,"SELECT count(*) FROM vka_queue.events WHERE state='failed'") == [(1,)]


def test_atomic_concurrent_admission_budget(repo, pg_dsn):
    authorize(repo); url_run(repo); task=repo.claim_source('w')
    barrier=Barrier(8)
    def attempt(_):
        barrier.wait()
        results=[]
        for i in range(4):
            try:
                results.append(repo.admit_request(task['id'],task['lease_token'],'https://example.org/a'))
            except SourceJobError as e:
                results.append(e.code)
        return results
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=sum(pool.map(attempt,range(8)),[])
    assert results.count(True)==20 and results.count('attempt_limit')==12
    assert sql(pg_dsn,'SELECT request_count FROM vka_source.runs') == [(20,)]
    assert sql(pg_dsn,'SELECT sequence FROM vka_source.requests ORDER BY sequence') == [(i,) for i in range(1,21)]


def test_one_run_only_one_claim_and_stale_token_rejected(repo, pg_dsn):
    upload(repo)
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims=list(pool.map(lambda i:repo.claim_source(f'w{i}'),range(8)))
    assert sum(c is not None for c in claims)==1
    task=next(c for c in claims if c)
    sql(pg_dsn,"UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp()-interval '1 second' RETURNING id")
    assert repo.recover_sources()==1
    assert repo.claim_source('new') is None
    assert repo.heartbeat(task['id'],task['lease_token']) is False
    with pytest.raises(SourceJobError,match='lease_lost'):
        repo.payload(task['id'],task['lease_token'])


@pytest.mark.parametrize('stage', ['admit', 'handoff'])
def test_last_source_guard_rechecks_natural_expiry(repo, pg_dsn, monkeypatch, stage):
    if stage=='admit':
        authorize(repo); url_run(repo); task=repo.claim_source('w')
    else:
        _,task=network_result(repo)
    original=repo._final_guard
    calls=0
    def expiry_at_final_guard(conn,row,token,stop=None,**kwargs):
        nonlocal calls
        calls+=1
        if (stage=='admit' or calls==2):
            conn.execute("UPDATE vka_source.policies SET expires_at=clock_timestamp()+interval '0.1 second'")
            conn.execute('SELECT pg_sleep(0.2)')
        return original(conn,row,token,stop,**kwargs)
    monkeypatch.setattr(repo,'_final_guard',expiry_at_final_guard)
    with pytest.raises(SourceJobError,match='authorization_required'):
        if stage=='admit':
            repo.admit_request(task['id'],task['lease_token'],'https://example.org/a')
        else:
            repo.prepare_index(task['id'],task['lease_token'])
    assert sql(pg_dsn,'SELECT count(*) FROM vka_queue.import_jobs') == [(0,)]
    assert sql(pg_dsn,"SELECT state FROM vka_queue.tasks") == [('running',)]
    if stage=='admit':
        assert sql(pg_dsn,'SELECT request_count FROM vka_source.runs') == [(0,)]
        assert sql(pg_dsn,'SELECT count(*) FROM vka_source.requests') == [(0,)]
    else:
        assert sql(pg_dsn,'SELECT extracted_text IS NOT NULL FROM vka_source.items') == [(True,)]


def test_final_import_lease_sql_cannot_outlive_authorization(repo, pg_dsn, monkeypatch):
    _,task=network_result(repo)
    receipt=repo.prepare_index(task['id'],task['lease_token'])
    imports=ImportRepository(pg_dsn); child=imports.claim_import('w')
    original_public=imports._public
    original_live=imports._live
    checks=0
    def start_natural_expiry(conn,row):
        result=original_public(conn,row)
        # Start a real PG wall clock boundary after publication writes, before final checks.
        conn.execute("UPDATE vka_source.policies SET expires_at=clock_timestamp()+interval '0.25 second'")
        return result
    def delayed_final_sql(conn,row,token):
        nonlocal checks
        checks+=1
        if checks==3:
            conn.execute('SELECT pg_sleep(0.5)')
        return original_live(conn,row,token)
    monkeypatch.setattr(imports,'_public',start_natural_expiry)
    monkeypatch.setattr(imports,'_live',delayed_final_sql)
    error=None
    try:
        imports.publish(child['id'],child['lease_token'],[[1.0]+[0.0]*1023])
    except ImportJobError as exc:
        error=exc.code
    evidence=dict(error=error,live_calls=checks,
        expired=sql(pg_dsn,'SELECT expires_at<clock_timestamp() FROM vka_source.policies'),
        child=sql(pg_dsn,'SELECT state FROM vka_queue.tasks WHERE id=%s',(child['id'],)),
        sources=sql(pg_dsn,'SELECT count(*) FROM vka_vector.sources'))
    print('FINAL_AUTH_EVIDENCE',evidence)
    assert error is not None, f'publication must reject natural expiry during final lease SQL: {evidence}'
    assert sql(pg_dsn,'SELECT count(*) FROM vka_vector.sources') == [(0,)]


@pytest.mark.parametrize('fault', ['event', 'connection'])
def test_handoff_failure_rolls_back_all_state(repo, pg_dsn, monkeypatch, fault):
    _,task=prepare(repo)
    original=repo._public
    def fail_receipt(conn,row):
        result=original(conn,row)
        assert result['phase']=='index_queued'
        if fault=='event':
            raise RuntimeError('synthetic failure after handoff writes')
        conn.close()
        raise psycopg.OperationalError('synthetic connection loss before commit')
    monkeypatch.setattr(repo,'_public',fail_receipt)
    with pytest.raises((RuntimeError,QueueError)):
        repo.prepare_index(task['id'],task['lease_token'])
    assert sql(pg_dsn,'SELECT count(*) FROM vka_queue.import_jobs') == [(0,)]
    assert sql(pg_dsn,'SELECT result_import_id FROM vka_source.runs') == [(None,)]
    assert sql(pg_dsn,'SELECT extracted_text FROM vka_source.items') == [('合成资料',)]
    assert sql(pg_dsn,'SELECT state FROM vka_queue.tasks') == [('running',)]
    assert sql(pg_dsn,"SELECT count(*) FROM vka_queue.events WHERE state='succeeded'") == [(0,)]


@pytest.mark.parametrize('action',['admit','handoff','submit'])
def test_commit_unknown_read_recovery_never_replays(repo, pg_dsn, monkeypatch, action):
    if action=='admit':
        authorize(repo); receipt=url_run(repo); task=repo.claim_source('w')
    elif action=='handoff':
        receipt,task=prepare(repo)
    transaction=repo._transaction
    @contextmanager
    def lose_reply_after_commit():
        with transaction() as conn:
            yield conn
        raise QueueError('synthetic reply loss after actual commit')
    with monkeypatch.context() as m:
        m.setattr(repo,'_transaction',lose_reply_after_commit)
        with pytest.raises(QueueError):
            if action=='admit':
                repo.admit_request(task['id'],task['lease_token'],'https://example.org/a')
            elif action=='handoff':
                repo.prepare_index(task['id'],task['lease_token'])
            else:
                upload(repo)
    recovered=repo.get_source_by_key('owner','topic','network' if action=='admit' else 'one')
    if action=='admit':
        assert recovered['request_count']==1
        sql(pg_dsn,"UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp()-interval '1 second' RETURNING id")
        assert repo.recover_sources()==1 and repo.claim_source('restart') is None
        assert sql(pg_dsn,'SELECT count(*) FROM vka_source.requests') == [(1,)]
    elif action=='handoff':
        assert recovered['phase']=='index_queued'
        assert sql(pg_dsn,'SELECT count(*) FROM vka_queue.import_jobs') == [(1,)]
        assert repo.claim_source('restart') is None
    else:
        assert upload(repo)==recovered
        assert sql(pg_dsn,'SELECT count(*) FROM vka_source.runs') == [(1,)]


def test_restart_retains_policy_request_artifact_and_handoff(repo, pg_dsn):
    receipt,task=network_result(repo)
    handoff=repo.prepare_index(task['id'],task['lease_token'])
    before=sql(pg_dsn,'SELECT raw FROM vka_source.artifacts')
    root=Path(os.environ['PGTEST_CLUSTER_ROOT']).resolve()
    assert root.parent==Path('/private/tmp/vka-dev014-review-pg') and root.name.startswith('vka-pg-')
    assert (root/'DEV002_TEST_CLUSTER').is_file()
    subprocess.run(['pg_ctl','-D',str(root/'data'),'-m','fast','-w','restart','-l',str(root/'postgres.log')],check=True,capture_output=True,timeout=30)
    recovered=SourceRepository(pg_dsn)
    assert recovered.get_source_by_key('owner','topic','network')==handoff
    assert recovered.get_policy('owner','topic')['network_authorized']
    assert sql(pg_dsn,'SELECT raw FROM vka_source.artifacts')==before
    assert sql(pg_dsn,'SELECT request_count FROM vka_source.runs') == [(1,)]
    assert recovered.claim_source('restart') is None
    assert publish(pg_dsn)['result_current']


def test_owner_topic_isolation_and_retained_deleted_bytes(repo, pg_dsn):
    _,task=prepare(repo); repo.prepare_index(task['id'],task['lease_token']); publish(pg_dsn)
    for owner,topic in [('other','topic'),('owner','other')]:
        WorkspaceRepository(pg_dsn).create_topic(owner,topic,'isolated')
        repo.submit_upload(owner,topic,'one','合成资料'.encode(),'text/plain','one')
    assert sql(pg_dsn,'SELECT count(*) FROM vka_source.artifacts') == [(3,)]
    digest=hashlib.sha256('合成资料'.encode()).hexdigest()
    assert repo.provenance('other','topic','one',digest) is None
    assert repo.provenance('owner','other','one',digest) is None
    IndexRepository(pg_dsn).delete_source('owner','topic','one')
    assert repo.provenance('owner','topic','one',digest) is None
    assert sql(pg_dsn,'SELECT count(*) FROM vka_source.artifacts') == [(3,)]


def test_real_200mib_capacity_retained_after_cancel(repo, pg_dsn):
    for i in range(10):
        raw=bytes([65+i])*(20*1024**2)
        receipt=repo.submit_upload('owner','topic',f's{i}',raw,'text/plain',f'k{i}')
        assert repo.cancel_source('owner','topic',receipt['task_id'])
    assert sql(pg_dsn,'SELECT sum(octet_length(raw)) FROM vka_source.artifacts') == [(200*1024**2,)]
    with pytest.raises(SourceJobError,match='content_limit'):
        repo.submit_upload('owner','topic','overflow',b'x','text/plain','overflow')
    assert sql(pg_dsn,'SELECT count(*) FROM vka_source.runs') == [(10,)]
    # Already-stored bytes still deduplicate within this exact owner/topic at the cap.
    assert repo.submit_upload('owner','topic','same',b'A'*(20*1024**2),'text/plain','same')
    assert sql(pg_dsn,'SELECT sum(octet_length(raw)) FROM vka_source.artifacts') == [(200*1024**2,)]
