import asyncio
import contextlib
import copy
from datetime import datetime, UTC
import http.client
import json
import logging
import os
import socket
import threading
import time
from uuid import uuid4
from unittest.mock import Mock

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest
import uvicorn
from fastapi.testclient import TestClient
from vka_api.main import create_app
from vka_api.local_http import LocalHTTP, MAX_SOURCE_BYTES
from vka_core.config import Settings
from vka_core.source_jobs import SourceRepository, SourceJobError, FAILURES
from vka_core.queue import QueueError
from vka_core.workspace import WorkspaceRepository
from vka_core import source_worker
from vka_worker import main as worker_main
from vka_core.source_supervisor import SourceProcessError
from vka_core.fetch_supervisor import FetchProcessError

TOKEN = 'independent-review-token-0000000000'
BASE = '/v1/topics/topic'
UPLOAD = BASE + '/source-uploads/source/key'
SECRET = 'synthetic-secret-not-for-response'

@pytest.fixture
def repo():
    admin = os.environ['PGTEST_DSN']
    name = 'independent_' + uuid4().hex
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    dsn = make_conninfo(admin, dbname=name)
    r = SourceRepository(dsn)
    r.migrate()
    WorkspaceRepository(dsn).create_topic('owner','topic','synthetic')
    try:
        yield r, dsn
    finally:
        with psycopg.connect(admin,autocommit=True) as c:
            c.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))

def settings(dsn, port=8000, owner='owner'):
    return Settings(_env_file=None, api_imports_enabled=True, api_sources_enabled=True,
                    database_url=dsn,api_owner_id=owner,api_token=TOKEN,api_port=port)

@contextlib.contextmanager
def client(r,dsn):
    app=create_app(settings(dsn))
    app.state.source_repository=r
    with TestClient(app,base_url='http://127.0.0.1:8000',client=('127.0.0.1',1),headers={'Authorization':'Bearer '+TOKEN}) as c:
        yield c

@contextlib.contextmanager
def server(r,dsn):
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    port=sock.getsockname()[1]
    app=create_app(settings(dsn,port))
    app.state.source_repository=r
    srv=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,access_log=False,log_config=None,proxy_headers=False,lifespan='on'))
    th=threading.Thread(target=srv.run,kwargs={'sockets':[sock]},daemon=True)
    th.start()
    deadline=time.monotonic()+5
    while not srv.started and th.is_alive() and time.monotonic()<deadline:
        time.sleep(.005)
    assert srv.started
    try:
        yield port
    finally:
        srv.should_exit=True
        th.join(8)
        sock.close()
        assert not th.is_alive()

def request(port,method,path,body=None,headers=None):
    h={'Authorization':'Bearer '+TOKEN}
    h.update(headers or {})
    with contextlib.closing(http.client.HTTPConnection('127.0.0.1',port,timeout=5)) as c:
        c.request(method,path,body=body,headers=h)
        response=c.getresponse()
        data=response.read()
        assert response.getheader('cache-control') == 'no-store'
        assert SECRET.encode() not in data
        return response.status,json.loads(data)

def poll_main(r,dsn,monkeypatch):
    monkeypatch.setattr(worker_main,'load_settings',lambda: settings(dsn))
    monkeypatch.setattr('vka_core.source_jobs.SourceRepository',lambda _:r)
    return worker_main.main(['--sources','--once'])

def test_socket_commit_unknown_recovers_by_original_key_and_owner(repo):
    r,dsn=repo
    class UnknownOnce:
        def __init__(self): self.once=True
        def __getattr__(self,name): return getattr(r,name)
        def submit_upload(self,*args,**kw):
            out=r.submit_upload(*args,**kw)
            if self.once:
                self.once=False
                raise QueueError(SECRET)
            return out
    with server(UnknownOnce(),dsn) as port:
        status,body=request(port,'POST',UPLOAD,b'committed bytes',{'Content-Type':'text/plain'})
        assert (status,body)==(503,{'error':{'code':'storage_outcome_unknown'}})
        status,body=request(port,'GET',BASE+'/collections/by-key/key')
        assert status==200 and body['job']['state']=='queued'
        task=body['job']['task_id']
        status,body=request(port,'POST',UPLOAD,b'committed bytes',{'Content-Type':'text/plain'})
        assert status==202 and body['job']['task_id']==task
        assert request(port,'POST',UPLOAD,b'different',{'Content-Type':'text/plain'})[0]==409
        assert request(port,'GET',BASE+'/collections/by-key/key?owner=other')[0]==400
        assert request(port,'GET','/v1/topics/else/collections/by-key/key')[0]==404
    with client(r,dsn) as c:
        assert c.get(BASE+'/collections/by-key/key',headers={'Authorization':'Bearer wrong'}).status_code==401
    with TestClient(create_app(settings(dsn,owner='other')),base_url='http://127.0.0.1:8000',client=('127.0.0.1',1),headers={'Authorization':'Bearer '+TOKEN}) as c:
        assert c.get(BASE+'/collections/by-key/key').status_code==404
    with psycopg.connect(dsn) as c:
        assert c.execute('SELECT count(*),max(attempts) FROM vka_queue.tasks').fetchone()==(1,0)

def test_socket_20mib_exact_boundary_and_auth_before_continue(repo):
    r,dsn=repo
    stub=Mock(wraps=r)
    receipt=dict(task_id=str(uuid4()),state='queued',phase='queued',request_count=0,error_code=None,source_ids=['source'],index=None)
    stub.submit_upload=Mock(return_value=receipt)
    with server(stub,dsn) as port:
        # No body is sent: receiving a final 401 without 100 proves auth precedes receive.
        with socket.create_connection(('127.0.0.1',port),timeout=4) as s:
            s.sendall((f'POST {UPLOAD} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: text/plain\r\nContent-Length: {MAX_SOURCE_BYTES}\r\nExpect: 100-continue\r\n\r\n').encode())
            first=s.recv(4096)
            assert first.startswith(b'HTTP/1.1 401') and b'100 Continue' not in first
        assert stub.submit_upload.call_count==0
        status,_=request(port,'POST',UPLOAD,b'x'*MAX_SOURCE_BYTES,{'Content-Type':'text/plain'})
        assert status==202
        assert len(stub.submit_upload.call_args.args[3])==MAX_SOURCE_BYTES
        with socket.create_connection(('127.0.0.1',port),timeout=4) as s:
            s.sendall((f'POST {UPLOAD} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {TOKEN}\r\nContent-Type: text/plain\r\nContent-Length: {MAX_SOURCE_BYTES+1}\r\nExpect: 100-continue\r\n\r\n').encode())
            assert s.recv(4096).startswith(b'HTTP/1.1 413')
        assert request(port,'POST',UPLOAD+'/',b'x'*131073,{'Content-Type':'text/plain'})[0]==413
        assert stub.submit_upload.call_count==1

def test_socket_disconnect_holds_upload_slot_until_sync_work_exits(repo):
    r,dsn=repo
    entered,release=threading.Event(),threading.Event()
    class Blocked:
        def __getattr__(self,name): return getattr(r,name)
        def submit_upload(self,*args,**kwargs):
            entered.set()
            assert release.wait(5)
            return r.submit_upload(*args,**kwargs)
    with server(Blocked(),dsn) as port:
        s=socket.create_connection(('127.0.0.1',port),timeout=4)
        s.sendall((f'POST {UPLOAD} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {TOKEN}\r\nContent-Type: text/plain\r\nContent-Length: 3\r\n\r\none').encode())
        assert entered.wait(3)
        s.shutdown(socket.SHUT_RDWR)
        s.close()
        try:
            assert request(port,'POST',UPLOAD,b'two',{'Content-Type':'text/plain'})==(503,{'error':{'code':'server_busy'}})
            assert request(port,'GET',BASE+'/collection-policy')[0]==200
        finally:
            release.set()
        deadline=time.monotonic()+3
        while True:
            status,body=request(port,'GET',BASE+'/collections/by-key/key')
            if status==200: break
            assert time.monotonic()<deadline
            time.sleep(.01)
        assert body['job']['state']=='queued'

@pytest.mark.parametrize('terminal',['cancelled','lease_expired'])
def test_independent_pg_terminal_wire_recovery(repo,terminal):
    r,dsn=repo
    with server(r,dsn) as port:
        status,body=request(port,'POST',UPLOAD,b'terminal fixture',{'Content-Type':'text/plain'})
        assert status==202
        task=body['job']['task_id']
        if terminal=='cancelled':
            assert request(port,'POST',BASE+f'/collections/{task}/cancel')==(200,{'cancelled':True})
        else:
            assert str(r.claim_source('independent')['id'])==task
            with psycopg.connect(dsn) as c:
                c.execute("UPDATE vka_queue.tasks SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",(task,))
            assert r.recover_sources()==1
        bykey=request(port,'GET',BASE+'/collections/by-key/key')
        assert bykey[0]==200 and bykey[1]['job']['error_code']==terminal
        assert request(port,'GET',BASE+f'/collections/{task}')==bykey
        assert r.claim_source('another') is None

def test_worker_all_source_failures_are_readable_and_no_success(repo,monkeypatch,capsys):
    r,dsn=repo
    original_payload=r.payload
    with client(r,dsn) as c:
        for n,code in enumerate(sorted(FAILURES)):
            key=f'k{n}'
            response=c.post(BASE+f'/source-uploads/s{n}/{key}',content=b'text',headers={'Content-Type':'text/plain'})
            assert response.status_code==202
            def failure(*a,**kw): raise SourceJobError(code)
            monkeypatch.setattr(r,'payload',failure)
            assert poll_main(r,dsn,monkeypatch)==2
            bykey=c.get(BASE+'/collections/by-key/'+key)
            assert bykey.status_code==200
            assert bykey.json()['job']['state']=='failed' and bykey.json()['job']['error_code']==code
            assert r.claim_source('no-retry') is None
    monkeypatch.setattr(r,'payload',original_payload)
    assert 'prepared an index task' not in capsys.readouterr().err

def test_worker_prepare_commit_unknown_is_not_retried_or_logged_success(repo,monkeypatch,capsys):
    r,dsn=repo
    run=r.submit_upload('owner','topic','source',b'synthetic markdown','text/markdown','key')
    prepare=r.prepare_index
    calls=[]
    def unknown(*args,**kw):
        calls.append(1)
        prepare(*args,**kw)
        raise QueueError(SECRET)
    monkeypatch.setattr(r,'prepare_index',unknown)
    assert poll_main(r,dsn,monkeypatch)==2
    log=capsys.readouterr().err
    assert SECRET not in log and 'prepared an index task' not in log
    with client(r,dsn) as c:
        body=c.get(BASE+'/collections/by-key/key').json()['job']
        assert body['task_id']==run['task_id'] and body['phase']=='index_queued'
        assert body['index']['result_current'] is False
    assert poll_main(r,dsn,monkeypatch)==0
    assert calls==[1]
    with psycopg.connect(dsn) as c:
        assert c.execute('SELECT kind,count(*) FROM vka_queue.tasks GROUP BY kind ORDER BY kind').fetchall()==[('source_collect',1),('txt_import',1)]

@pytest.mark.parametrize('fault',['cancel','stop','revoke'])
def test_worker_fault_during_parse_cannot_prepare_or_publish(repo,monkeypatch,capsys,fault):
    r,dsn=repo
    run=r.submit_upload('owner','topic','source',b'synthetic','text/plain','key')
    stop=threading.Event()
    parse=source_worker.parse_source
    with client(r,dsn) as c:
        def controlled(*args,**kw):
            out=parse(*args,**kw)
            if fault=='cancel':
                assert c.post(BASE+'/collections/'+run['task_id']+'/cancel').json()=={'cancelled':True}
            elif fault=='revoke':
                assert c.post(BASE+'/collection-policy',json={'mode':'local_only','allowed_hosts':[],'ttl_seconds':0}).status_code==200
            else:
                stop.set()
            return out
        monkeypatch.setattr(source_worker,'parse_source',controlled)
        assert source_worker.poll_sources(r,'independent',stop,logging.getLogger('independent'))==2
        response=c.get(BASE+'/collections/by-key/key')
        assert response.status_code==200
        body=response.json()['job']
        assert body['index'] is None and body['state']!='succeeded'
        if fault=='cancel': assert body['error_code']=='cancelled'
        if fault=='revoke': assert body['error_code']=='authorization_required'
        if fault=='stop': assert body['state']=='running'
    with psycopg.connect(dsn) as c:
        assert c.execute('SELECT count(*) FROM vka_queue.import_jobs').fetchone()==(0,)
    assert 'prepared an index task' not in capsys.readouterr().err

def test_worker_http_revoke_before_attempt_preserves_authorization_failure(repo,monkeypatch):
    r,dsn=repo
    r.set_policy('owner','topic',mode='progressive',allowed_hosts=['example.org'],ttl_seconds=600)
    run=r.submit_urls('owner','topic',[{'source_id':'web','url':'https://example.org/explicit'}],'key')
    with client(r,dsn) as c:
        def controlled(url,*,on_attempt,**kwargs):
            assert c.post(BASE+'/collection-policy',json={'mode':'local_only','allowed_hosts':[],'ttl_seconds':0}).status_code==200
            try:
                on_attempt(url)
            except Exception:
                raise FetchProcessError('monitor_failed') from None
            raise AssertionError('admission must reject before any HTTP')
        monkeypatch.setattr(source_worker,'fetch_supervised',controlled)
        assert source_worker.poll_sources(r,'independent',threading.Event(),logging.getLogger('independent'))==2
        body=c.get(BASE+'/collections/by-key/key').json()['job']
        assert body['task_id']==run['task_id'] and body['error_code']=='authorization_required'
        assert body['request_count']==0 and body['index'] is None

def test_socket_duplicate_controls_and_decoded_paths_do_not_touch_repo(repo):
    r,dsn=repo
    spy=Mock(wraps=r)
    with server(spy,dsn) as port:
        for extra in ['Content-Type: text/plain\r\nContent-Type: text/plain',
                      'Content-Type: text/plain; charset=utf-8; CHARSET=utf-8',
                      f'Authorization: Bearer {TOKEN}\r\nContent-Type: text/plain']:
            with socket.create_connection(('127.0.0.1',port),timeout=4) as s:
                s.sendall((f'POST {UPLOAD} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {TOKEN}\r\n{extra}\r\nContent-Length: 1\r\nConnection: close\r\n\r\nx').encode())
                data=b''
                while True:
                    part=s.recv(4096)
                    if not part: break
                    data+=part
                assert data.startswith((b'HTTP/1.1 400',b'HTTP/1.1 422'))
                assert SECRET.encode() not in data
        for path in [UPLOAD+'%0A', UPLOAD+'?owner=other',BASE+'/sources/source/provenance?version_sha256='+'a'*64+'&version_sha256='+'a'*64]:
            assert request(port,'POST' if 'source-uploads' in path else 'GET',path,b'x',{'Content-Type':'text/plain'})[0] in (400,422)
    spy.submit_upload.assert_not_called()
    spy.provenance.assert_not_called()
