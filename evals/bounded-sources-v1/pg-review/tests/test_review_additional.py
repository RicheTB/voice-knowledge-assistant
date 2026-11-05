import hashlib
import pytest
from datetime import UTC,datetime
from vka_core.import_jobs import ImportRepository,ImportJobError
from vka_core.source_jobs import SourceJobError
from vka_core.source_extract import extract_source
from vka_core.index_lifecycle import IndexRepository
from test_source_jobs_pg import repo,sql,authorize,url_run,publish
from test_review_independent import network_result


def test_slow_last_sql_itself_cannot_bypass_natural_expiry(repo,pg_dsn,monkeypatch):
    _,task=network_result(repo)
    repo.prepare_index(task['id'],task['lease_token'])
    imports=ImportRepository(pg_dsn); child=imports.claim_import('indexer')
    original=imports._live
    checks=0
    class SlowLastSQL:
        def __init__(self,conn): self.conn=conn
        def execute(self,query,args):
            assert query=='SELECT clock_timestamp()<%s AND clock_timestamp()<%s AS live'
            # Same predicate, actual server-side delay in the final SQL statement.
            return self.conn.execute(query+' FROM pg_sleep(1.0)',args)
    def slow(conn,row,token):
        nonlocal checks
        checks+=1
        return original(SlowLastSQL(conn) if checks==3 else conn,row,token)
    monkeypatch.setattr(imports,'_live',slow)
    sql(pg_dsn,"UPDATE vka_source.policies SET expires_at=clock_timestamp()+interval '0.5 second' RETURNING revision")
    error=None
    try:
        imports.publish(child['id'],child['lease_token'],[[1.0]+[0.0]*1023])
    except ImportJobError as e: error=e.code
    evidence=dict(error=error,calls=checks,expired=sql(pg_dsn,'SELECT expires_at<clock_timestamp() FROM vka_source.policies'),
        state=sql(pg_dsn,'SELECT state FROM vka_queue.tasks WHERE id=%s',(child['id'],)),
        sources=sql(pg_dsn,'SELECT count(*) FROM vka_vector.sources'))
    print('SLOW_SQL_EVIDENCE',evidence)
    assert error is not None,evidence
    assert sql(pg_dsn,'SELECT count(*) FROM vka_vector.sources')==[(0,)]


@pytest.mark.parametrize('change',['expire','revoke','cancel','delete'])
def test_child_publish_rejects_changed_context(repo,pg_dsn,change):
    _,task=network_result(repo); repo.prepare_index(task['id'],task['lease_token'])
    imports=ImportRepository(pg_dsn); child=imports.claim_import('indexer')
    if change=='expire':
        sql(pg_dsn,"UPDATE vka_source.policies SET expires_at=clock_timestamp()-interval '1 second' RETURNING revision")
    elif change=='revoke':
        repo.set_policy('owner','topic',mode='local_only',allowed_hosts=[],ttl_seconds=0)
    elif change=='cancel':
        assert repo.cancel_source('owner','topic',task['id'])
    else:
        IndexRepository(pg_dsn).delete_source('owner','topic','web')
    with pytest.raises(ImportJobError):
        imports.publish(child['id'],child['lease_token'],[[1.0]+[0.0]*1023])
    assert sql(pg_dsn,'SELECT count(*) FROM vka_vector.generations')==[(0,)]
    assert sql(pg_dsn,'SELECT count(*) FROM vka_vector.sources WHERE NOT deleted')==[(0,)]


@pytest.mark.parametrize('change',['expire','revoke','cancel','delete'])
def test_late_store_rejects_changed_context_without_raw_write(repo,pg_dsn,change):
    authorize(repo); url_run(repo); task=repo.claim_source('w')
    repo.admit_request(task['id'],task['lease_token'],'https://example.org/a')
    if change=='expire':
        sql(pg_dsn,"UPDATE vka_source.policies SET expires_at=clock_timestamp()-interval '1 second' RETURNING revision")
    elif change=='revoke':
        repo.set_policy('owner','topic',mode='local_only',allowed_hosts=[],ttl_seconds=0)
    elif change=='cancel':
        assert repo.cancel_source('owner','topic',task['id'])
    else:
        IndexRepository(pg_dsn).delete_source('owner','topic','web')
    raw=b'late independent source'
    with pytest.raises(SourceJobError):
        repo.store_result(task['id'],task['lease_token'],'web',raw,extract_source(raw,'text/plain'),
            original_uri='https://example.org/a',resolved_uri='https://example.org/a',fetched_at=datetime.now(UTC).isoformat())
    assert sql(pg_dsn,'SELECT count(*) FROM vka_source.artifacts')==[(0,)]
    assert sql(pg_dsn,'SELECT count(*) FROM vka_source.items')==[(0,)]


def test_provenance_survives_accepted_leading_unicode_bom(repo,pg_dsn):
    raw=b'<p>&#xfeff;Accepted HTML source.</p>'
    extracted=extract_source(raw,'text/html')
    assert extracted['text'].startswith('\ufeff')
    receipt=repo.submit_upload('owner','topic','html',raw,'text/html','html')
    task=repo.claim_source('w')
    repo.store_result(task['id'],task['lease_token'],'html',raw,extracted,original_uri='upload:html',
        resolved_uri='upload:html',fetched_at=datetime.now(UTC).isoformat())
    handoff=repo.prepare_index(task['id'],task['lease_token'])
    indexed_version=handoff['index']['inputs'][0]['version_sha256']
    stored_version=sql(pg_dsn,'SELECT version_sha256 FROM vka_source.items')[0][0]
    assert publish(pg_dsn)['result_current']
    provenance=repo.provenance('owner','topic','html',indexed_version)
    evidence=dict(indexed_version=indexed_version,stored_version=stored_version,provenance=provenance)
    print('BOM_PROVENANCE_EVIDENCE',evidence)
    assert provenance is not None,evidence
    assert provenance['raw_sha256']==hashlib.sha256(raw).hexdigest()
