import asyncio
import copy
from datetime import datetime, UTC
import json
from pathlib import Path
import threading
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_api.local_http import LocalHTTP, MAX_SOURCE_BYTES
from vka_core.config import Settings
from vka_core.source_jobs import SourceRepository

OUT=Path('/private/tmp/vka-dev014-review-http')
TOKEN='independent-review-token-0000000000'
BASE='/v1/topics/topic'
UPLOAD=BASE+'/source-uploads/source/key'
TASK='12345678-1234-4234-9234-123456789012'
DIGEST='a'*64
SECRET='synthetic-private-field'
def setup():
    cfg=Settings(_env_file=None,api_imports_enabled=True,api_sources_enabled=True,
        database_url='host=/private/tmp/never-connected user=synthetic dbname=synthetic',api_token=TOKEN,api_owner_id='owner')
    app=create_app(cfg)
    repo=Mock(spec=SourceRepository)
    app.state.source_repository=repo
    policy=dict(mode='local_only',allowed_hosts=[],revision=1,expires_at=None,network_authorized=False,
                max_sources=5,max_requests=20,run_seconds=600,search_provider='not_configured')
    repo.get_policy.return_value=policy
    repo.submit_upload.return_value=dict(task_id=TASK,state='queued',phase='queued',request_count=0,error_code=None,source_ids=['source'],index=None)
    provenance=dict(raw_sha256=DIGEST,raw_size=10,media_type='text/plain',original_uri='upload:source',resolved_uri='upload:source',fetched_at=datetime(2026,11,5,tzinfo=UTC),title='synthetic',page_count=None,parser_version='vka-source-v1',version_sha256=DIGEST)
    repo.provenance.return_value=provenance
    return app,repo,cfg

async def wire(app,path,events,method='POST',headers=()):
    sent=[]
    reads=[]
    async def receive():
        reads.append(1)
        assert events
        return events.pop(0)
    async def send(message): sent.append(message)
    await app(dict(type='http',asgi={'version':'3.0'},http_version='1.1',scheme='http',root_path='',path=path,raw_path=path.encode(),query_string=b'',method=method,
        headers=[(b'host',b'127.0.0.1:8000'),(b'authorization',('Bearer '+TOKEN).encode()),(b'content-type',b'text/plain'),*headers],server=('127.0.0.1',8000),client=('127.0.0.1',1)),receive,send)
    return sent,reads

def test_asgi_chunked_exact_limit_overflow_and_partial_disconnect():
    async def run():
        app,repo,cfg=setup()
        transport=LocalHTTP(app,config=cfg)
        # No Content-Length: independently enforce the actual accumulated byte count.
        chunk=b'x'*(1024**2)
        events=[dict(type='http.request',body=chunk,more_body=True) for _ in range(20)]
        events.append(dict(type='http.request',body=b'z',more_body=False))
        sent,reads=await wire(transport,UPLOAD,events,headers=[(b'transfer-encoding',b'chunked')])
        assert sent[0]['status']==413 and len(reads)==21
        repo.submit_upload.assert_not_called()
        sent,_=await wire(transport,UPLOAD,[dict(type='http.request',body=b'partial',more_body=True),dict(type='http.disconnect')])
        assert sent==[] and transport.in_flight==transport.source_uploads==0
        repo.submit_upload.assert_not_called()
        events=[dict(type='http.request',body=chunk,more_body=(i<19)) for i in range(20)]
        sent,reads=await wire(transport,UPLOAD,events)
        assert sent[0]['status']==202 and len(reads)==20
        assert len(repo.submit_upload.call_args.args[3])==MAX_SOURCE_BYTES
        assert transport.in_flight==transport.source_uploads==0
    asyncio.run(run())

def test_all_eight_cancelled_asgi_transports_retain_real_sync_thread_capacity():
    async def run():
        app,repo,cfg=setup()
        transport=LocalHTTP(app,config=cfg)
        release=threading.Event()
        lock=threading.Lock()
        entered=0
        def blocked(*args,**kwargs):
            nonlocal entered
            with lock: entered+=1
            assert release.wait(5)
            return repo.get_policy.return_value
        repo.get_policy.side_effect=blocked
        tasks=[asyncio.create_task(wire(transport,BASE+'/collection-policy',[dict(type='http.request',body=b'')],method='GET')) for _ in range(8)]
        try:
            for _ in range(500):
                if entered==8: break
                await asyncio.sleep(.002)
            assert entered==8 and transport.in_flight==8
            for task in tasks: task.cancel()
            result=await asyncio.gather(*tasks,return_exceptions=True)
            assert all(isinstance(x,asyncio.CancelledError) for x in result)
            sent,reads=await wire(transport,BASE+'/collection-policy',[],method='GET')
            assert sent[0]['status']==503 and reads==[] and transport.in_flight==8
        finally:
            release.set()
            await asyncio.gather(*tasks,return_exceptions=True)
        for _ in range(500):
            if transport.in_flight==0: break
            await asyncio.sleep(.002)
        assert transport.in_flight==transport.source_uploads==0
    asyncio.run(run())

def test_response_actual_date_digest_schema_and_recursive_whitelist():
    app,repo,_=setup()
    path=BASE+'/sources/source/provenance?version_sha256='+DIGEST
    original=copy.deepcopy(repo.provenance.return_value)
    with TestClient(app,base_url='http://127.0.0.1:8000',client=('127.0.0.1',1),headers={'Authorization':'Bearer '+TOKEN}) as c:
        repo.provenance.return_value.update(raw=SECRET,dsn=SECRET,lease_token=SECRET)
        response=c.get(path)
        assert response.status_code==200 and SECRET not in response.text
        assert set(response.json()['provenance'])==set(original)
        assert response.json()['provenance']['fetched_at']=='2026-11-05T00:00:00Z'
        for field,value in [('fetched_at',datetime(2026,11,5)),('fetched_at','2026-11-05T00:00:00Z'),('raw_sha256',DIGEST+'\n'),('raw_size',True),('page_count',201),('parser_version','bad\n')]:
            repo.provenance.return_value=original|{field:value}
            response=c.get(path)
            assert response.status_code==500,(field,value,response.text)
            assert response.json()=={'error':{'code':'operation_failed'}}
        schema=c.get('/openapi.json').json()['components']['schemas']['Provenance']
        assert schema['additionalProperties'] is False
        assert schema['properties']['fetched_at']['format']=='date-time'
        assert set(schema['required'])==set(original)

def test_document_provenance_uri_trust_boundary():
    app,repo,_=setup()
    original=copy.deepcopy(repo.provenance.return_value)
    observed=[]
    with TestClient(app,base_url='http://127.0.0.1:8000',client=('127.0.0.1',1),headers={'Authorization':'Bearer '+TOKEN}) as c:
        for uri in ['javascript:alert(1)','file:///synthetic/private','https://user:pass@example.org/a','upload:other-source','https://example.org/a\n']:
            repo.provenance.return_value=original|{'original_uri':uri,'resolved_uri':uri}
            response=c.get(BASE+'/sources/source/provenance?version_sha256='+DIGEST)
            observed.append({'uri':uri,'status':response.status_code})
    # Characterize the actual boundary, not an assertion that this is externally reachable.
    (OUT/'response-uri-boundary.json').write_text(json.dumps(observed,indent=2))
    assert all(x['status']==200 for x in observed)
