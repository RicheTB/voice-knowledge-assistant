"""Independent synthetic child behaviors. Never real DNS/network/provider IO."""
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import time
from email.message import Message

MODE, LOG, OPTIONS, RAWFD = sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3]), int(sys.argv[4])
def audit(event,args):
    if event in ('socket.connect','socket.getaddrinfo'):
        raise RuntimeError('Real networking forbidden in process fixture')
sys.addaudithook(audit)
def event(kind, **values):
    with LOG.open('a') as stream:
        stream.write(json.dumps(dict(event=kind,time=time.monotonic(),pid=os.getpid(),**values))+'\n')
def emit(value):
    print(json.dumps(value,separators=(',',':')),flush=True)
event('started')

if MODE.startswith('parse'):
    if MODE=='parse_sleep':
        time.sleep(30)
    if MODE=='parse_over':
        os.write(1,b'x'*(512*1024+1)); time.sleep(30)
    value=dict(text='synthetic body',title='',page_count=None,media_type='text/plain',parser_version='review-v1')
    value.update(OPTIONS.get('changes',{}))
    raw=json.dumps(value)
    if MODE=='parse_duplicate':
        raw=raw.replace('"text":', '"text":"first","text":',1)
    if MODE=='parse_trailer':
        raw+='\n{}'
    if MODE=='parse_stderr':
        os.write(2,b'SYNTHETIC_SECRET_CHILD_STDERR')
    print(raw,flush=True)
    sys.exit(OPTIONS.get('exit',0))

if MODE.startswith('actual'):
    from vka_core import source_fetch as sf, source_downloader as d
    def resolver(host,*args):
        event('dns',host=host)
        if MODE=='actual_dns_block':
            time.sleep(30)
        return [(socket.AF_INET,socket.SOCK_STREAM,socket.IPPROTO_TCP,'',('93.184.216.34',443))]
    class Response:
        def __init__(self,target):
            self.status=302 if MODE=='actual_redirect' and target=='/' else 200
            self.headers=Message()
            if self.status==302:
                self.headers['Location']='/next'
            else:
                self.headers['Content-Type']='text/plain'
                self.headers['Content-Length']='5'
            self.stream=io.BytesIO(b'hello')
        def read1(self,n):
            return self.stream.read(n)
        def close(self):
            self.stream.close()
    class Connection:
        def __init__(self,*args):
            event('connect')
        def request(self,method,target,headers):
            self.target=target
            event('GET',target=target)
            if MODE=='actual_http_block':
                time.sleep(30)
        def getresponse(self):
            return Response(self.target)
        def close(self):
            event('connection_closed')
    sf._resolver=resolver
    sf._connection_factory=Connection
    sys.exit(d.main(['--raw-fd',str(RAWFD)]))

config=json.loads(sys.stdin.readline())
event('config')
url=config['url']
attempt=dict(type='attempt',sequence=1,url=url)
if MODE=='control_over':
    os.write(1,b'x'*(512*1024+1)); time.sleep(30)
if MODE=='raw_over':
    os.ftruncate(RAWFD,20*1024**2+1); time.sleep(30)
if MODE=='pipeline':
    os.write(1,(json.dumps(attempt)+'\n'+json.dumps(dict(type='attempt',sequence=2,url=url))+'\n').encode())
    time.sleep(30)
if MODE=='wrong_sequence':
    attempt['sequence']=2
if MODE=='wrong_attempt_url':
    attempt['url']='https://denied.fixture.test/'
if MODE=='partial_attempt':
    raw=json.dumps(attempt).encode()
    os.write(1,raw[:10]); event('partial_written'); time.sleep(.15)
    os.write(1,raw[10:]+b'\n'); event('complete_written')
else:
    emit(attempt)
ack=sys.stdin.readline()
event('ack',value=ack)
if not ack:
    sys.exit(2)
size=OPTIONS.get('body_size',5)
body=b'hello' if size==5 else b'x'*size
view=memoryview(body)
while view:
    n=os.write(RAWFD,view[:65536]);view=view[n:]
done=dict(type='done',media_type='text/plain',original_uri=url,resolved_uri=url,
    fetched_at='2026-11-05T00:00:00Z',attempts=1,redirects=0,
    raw_size=len(body),raw_sha256=hashlib.sha256(body).hexdigest())
done.update(OPTIONS.get('changes',{}))
if MODE=='duplicate_done_key':
    raw=json.dumps(done).replace('"raw_size":','"raw_size":999,"raw_size":',1)
    print(raw,flush=True)
else:
    emit(done)
if MODE=='tamper_after_done':
    os.pwrite(RAWFD,b'X',0)
if MODE=='trailing_record':
    emit({})
if MODE=='child_stderr':
    os.write(2,b'SYNTHETIC_SECRET_CHILD_STDERR')
event('finished')
sys.exit(OPTIONS.get('exit',0))
