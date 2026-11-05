"""Independent process boundary probes; real children, ps, signals and files."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from unittest.mock import patch
from vka_core import source_supervisor as ps, fetch_supervisor as fs

ROOT=Path('/private/tmp/vka-dev014-review-process/retest-parser-20261105')
REPO=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
URL='https://source.fixture.test/'
RESULTS=[]
SELECT=set(sys.argv[1:])
REAL_POPEN=subprocess.Popen
os.environ.clear()
os.environ.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',TMPDIR=str(ROOT))
tempfile.tempdir=str(ROOT)

def audit(event,args):
    if event in ('socket.connect','socket.getaddrinfo'):
        raise RuntimeError('Real network forbidden')
    if event=='open' and args[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):
        p=args[0]
        if isinstance(p,(str,bytes)):
            p=Path(os.fsdecode(p)).resolve()
            if p!=Path('/dev/null') and ROOT not in p.parents:
                raise RuntimeError('Out-of-scope write forbidden')
sys.addaudithook(audit)

def record(name,fn):
    if SELECT and name not in SELECT:
        return
    start=time.monotonic()
    try:
        detail=fn()
        item=dict(name=name,passed=True,detail=detail)
    except Exception as exc:
        item=dict(name=name,passed=False,error=str(exc),traceback=traceback.format_exc())
    item['elapsed_s']=round(time.monotonic()-start,4)
    RESULTS.append(item)
    print(json.dumps(item),flush=True)

class Harness:
    def __init__(self,kind,mode,options=None):
        self.module=fs if kind=='fetch' else ps
        self.kind,self.mode,self.options=kind,mode,options or {}
        self.children,self.directories=[],[]
        self.stack=contextlib.ExitStack()
        self.case=Path(tempfile.mkdtemp(prefix='probe-'+kind+'-',dir=ROOT))
        self.log=self.case/'events.jsonl'
    def __enter__(self):
        original=tempfile.mkdtemp
        def temporary(**kw):
            path=original(dir=self.case,**kw);self.directories.append(Path(path));return path
        self.stack.enter_context(patch.object(tempfile,'mkdtemp',temporary))
        self.stack.enter_context(patch.object(self.module,'_start_downloader' if self.kind=='fetch' else '_start_parser',self.spawn))
        return self
    def spawn(self,*args):
        if self.kind=='fetch':
            output,raw,cwd=args;inp=subprocess.PIPE;fd=raw.fileno();passed=(fd,)
        else:
            inp,output,media,cwd=args;fd=-1;passed=()
        assert cwd.stat().st_mode & 0o777==0o700
        assert os.fstat(output.fileno()).st_mode & 0o777==0o600
        script="import runpy; runpy.run_path("+repr(str(ROOT/'child_fixture.py'))+",run_name='__main__')"
        child=REAL_POPEN([sys.executable,'-I','-B','-c',script,self.mode,str(self.log),json.dumps(self.options),str(fd)],
            stdin=inp,stdout=output,stderr=subprocess.DEVNULL,cwd=cwd,
            pass_fds=passed,start_new_session=True,close_fds=True,
            env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
        self.children.append(child)
        return child
    def events(self):
        if not self.log.exists():return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]
    def call(self,**changes):
        opts=dict(heartbeat=lambda:True,stop=threading.Event(),wall_seconds=2)
        opts.update(changes)
        before=time.monotonic()
        try:
            if self.kind=='fetch':
                opts.setdefault('on_attempt',lambda url:True)
                result=fs.fetch_supervised(URL,allowed_hosts=['source.fixture.test'],**opts)
            else:
                result=ps.parse_source(b'synthetic','text/plain',**opts)
            self.result=result
            self.outcome=dict(code='success',length=len(result.get('raw',result.get('text',''))))
        except (fs.FetchProcessError,ps.SourceProcessError) as exc:
            self.result=None
            self.outcome=dict(code=exc.code,traceback_has_secret='SYNTHETIC_SECRET' in ''.join(traceback.format_exception(exc)))
        self.outcome['call_elapsed_s']=round(time.monotonic()-before,4)
        return self.outcome
    def evidence(self):
        return dict(outcome=self.outcome,events=self.events(),children=[dict(pid=p.pid,returncode=p.poll()) for p in self.children],
            directories_removed=all(not p.exists() for p in self.directories))
    def __exit__(self,*args):
        living=[p for p in self.children if p.poll() is None]
        leftovers=[p for p in self.directories if p.exists()]
        # Emergency fixture cleanup is recorded as test failure, never a pass.
        for p in living:
            os.killpg(p.pid,signal.SIGKILL);p.wait(2)
        self.stack.close()
        assert not living, 'Production left a child alive'
        assert not leftovers, 'Production left its private directory'

def simple(kind,mode,expected='success',options=None,**kwargs):
    with Harness(kind,mode,options) as h:
        assert h.call(**kwargs)['code']==expected,h.evidence()
        assert not h.outcome.get('traceback_has_secret'),h.evidence()
        return h.evidence()

def blocked(kind,callback,bound,final=False):
    mode='fake_success' if kind=='fetch' else 'parse_success'
    if not final:
        mode='actual_ok' if callback=='admission' else ('actual_dns_block' if kind=='fetch' else 'parse_sleep')
    with Harness(kind,mode) as h:
        entered,release,stop=threading.Event(),threading.Event(),threading.Event()
        heartbeats=[]
        def block():
            entered.set();release.wait(3);return True
        def heartbeat():
            heartbeats.append(time.monotonic())
            return block() if callback=='heartbeat' and len(heartbeats)==2 else True
        with contextlib.ExitStack() as patches:
            patches.enter_context(patch.object(h.module,'HEARTBEAT_SECONDS',10 if final or callback=='admission' else .03))
            patches.enter_context(patch.object(h.module,'LEASE_SECONDS',.35 if bound=='lease' else 30))
            opts=dict(heartbeat=heartbeat,stop=stop,wall_seconds=.35 if bound=='wall' else 2)
            if kind=='fetch':opts['on_attempt']=lambda u:block() if callback=='admission' else True
            parent=threading.Thread(target=lambda:h.call(**opts),name='review-parent')
            parent.start()
            try:
                assert entered.wait(2),h.events()
                if bound=='stop':stop.set()
                if not final:
                    h.children[0].wait(timeout=1.2)
                    child_code=h.children[0].returncode
                    assert child_code!=0
                else:
                    assert h.children[0].poll()==0
                    release.wait(.45)
                observed=dict(parent_still_blocked=parent.is_alive(),child_code=h.children[0].poll())
                assert observed['parent_still_blocked']
            finally:
                release.set();parent.join(4)
            assert not parent.is_alive()
            expected={'wall':'resource_limit','lease':'lease_lost','stop':'stopped'}[bound]
            assert h.outcome['code']==expected,h.evidence()
            if callback=='admission':
                assert not any(x['event'] in ('connect','GET') for x in h.events()),h.events()
            return dict(**h.evidence(),observed=observed)

def dns_block():
    admitted=[]
    with Harness('fetch','actual_dns_block') as h:
        assert h.call(wall_seconds=.35,on_attempt=lambda u:admitted.append(u) or True)['code']=='resource_limit'
        assert not admitted and any(x['event']=='dns' for x in h.events())
        assert not any(x['event'] in ('connect','GET') for x in h.events())
        return h.evidence()

def ack_boundary(refuse=False):
    calls=[]
    with Harness('fetch','actual_redirect') as h:
        def admit(url):
            calls.append(url)
            gets=sum(e['event']=='GET' for e in h.events())
            assert gets==len(calls)-1,(gets,calls,h.events())
            return not refuse or len(calls)==1
        expected='attempt_limit' if refuse else 'success'
        assert h.call(on_attempt=admit)['code']==expected,h.evidence()
        assert len(calls)==2
        assert sum(e['event']=='GET' for e in h.events())==(1 if refuse else 2)
        return dict(**h.evidence(),admitted=calls)

def final_refusal(kind,state):
    with Harness(kind,'fake_success' if kind=='fetch' else 'parse_success') as h:
        n=0;stop=threading.Event()
        def heartbeat():
            nonlocal n
            n+=1
            if n==1:return True
            if state=='exception':raise OSError('SYNTHETIC_SECRET_DATABASE')
            if state=='stop':stop.set();return True
            return False
        assert h.call(heartbeat=heartbeat,stop=stop)['code']=={'false':'lease_lost','stop':'stopped','exception':'monitor_failed'}[state],h.evidence()
        assert n==2
        return h.evidence()

def rss_case(kind):
    with Harness(kind,'actual_dns_block' if kind=='fetch' else 'parse_sleep') as h,patch.object(h.module,'MAX_RSS',1024*1024):
        assert h.call()['code']=='resource_limit',h.evidence()
        return h.evidence()

def killpg_fault(kind):
    with Harness(kind,'actual_dns_block' if kind=='fetch' else 'parse_sleep') as h:
        calls=[]
        original=os.killpg
        def broken(pid,sig):
            if any(p.pid==pid for p in h.children):
                calls.append((pid,sig));raise OSError('SYNTHETIC_SECRET_KILL_PATH')
            return original(pid,sig)
        out,err=io.StringIO(),io.StringIO()
        with patch.object(os,'killpg',broken),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            assert h.call(wall_seconds=.25)['code']=='monitor_failed',h.evidence()
        assert calls and all(p.poll() is not None for p in h.children)
        assert 'SYNTHETIC_SECRET' not in out.getvalue()+err.getvalue()
        return dict(**h.evidence(),captured_stderr=err.getvalue(),group_kill_failures=len(calls))

def remove_fault(kind):
    import shutil
    with Harness(kind,'fake_success' if kind=='fetch' else 'parse_success') as h:
        original=shutil.rmtree
        calls=[]
        def remove(path,*args,**kwargs):
            original(path,*args,**kwargs)
            if Path(path) in h.directories:
                calls.append(str(path));raise OSError('SYNTHETIC_SECRET_REMOVE_PATH')
        with patch.object(shutil,'rmtree',remove):
            assert h.call()['code']=='monitor_failed',h.evidence()
        assert calls
        return h.evidence()

def close_fault(kind):
    with Harness(kind,'fake_success' if kind=='fetch' else 'parse_success') as h:
        original=os.fdopen
        closed=[]
        class ClosingFile:
            def __init__(self,file):self.file=file
            def __getattr__(self,name):return getattr(self.file,name)
            def close(self):
                self.file.close()
                closed.append(self.file.closed)
                raise OSError('SYNTHETIC_SECRET_CLOSE_PATH')
        def wrapped(*args,**kwargs):return ClosingFile(original(*args,**kwargs))
        with patch.object(os,'fdopen',wrapped):
            assert h.call()['code']=='monitor_failed',h.evidence()
        assert closed==[True,True],closed
        return dict(**h.evidence(),real_files_closed=closed)

def startup_inspection(kind):
    module=fs if kind=='fetch' else ps
    case=Path(tempfile.mkdtemp(prefix='startup-'+kind+'-',dir=ROOT))
    (case/'fixture_module.py').write_text('VALUE=1\n')
    (case/'sitecustomize.py').write_text("raise RuntimeError('SYNTHETIC_SECRET_STARTUP')\n")
    r,w=os.pipe();os.set_inheritable(r,True)
    script="""
import sys,os,json
try:
    os.fstat(EXTRA_FD)
    extra_open=True
except OSError:
    extra_open=False
before={'isolated':sys.flags.isolated,'dont_write_bytecode':sys.dont_write_bytecode,'env_keys':sorted(os.environ),'secret_in_env':any('SYNTHETIC_SECRET' in k or 'SYNTHETIC_SECRET' in v for k,v in os.environ.items()),'extra_fd_open':extra_open}
sys.path.append(os.getcwd())
import fixture_module
print(json.dumps(before))
""".replace('EXTRA_FD',str(r))
    captured={}
    def inspect_spawn(args,**kwargs):
        captured.update(args=args,env=kwargs.get('env'))
        pos=args.index('-m')
        # Preserve production flags/env/fds; replace only module entrypoint.
        return REAL_POPEN(args[:pos]+['-c',script],**kwargs)
    try:
        with (case/'input').open('w+b') as inp,(case/'output').open('w+b') as out,(case/'raw').open('w+b') as raw:
            with patch.dict(os.environ,{'SYNTHETIC_SECRET':'SYNTHETIC_SECRET_VALUE','PYTHONPATH':str(case)}),patch.object(subprocess,'Popen',inspect_spawn):
                child=module._start_downloader(out,raw,case) if kind=='fetch' else module._start_parser(inp,out,'text/plain',case)
                if child.stdin:child.stdin.close()
                assert child.wait(3)==0
            out.seek(0);result=json.loads(out.read())
        assert result['isolated']==1 and not result['secret_in_env'] and not result['extra_fd_open'],result
        result['bytecode_created']=bool(list((case/'__pycache__').glob('fixture_module*')))
        result['production_args']=captured['args']
        return result
    finally:
        os.close(r);os.close(w)

def bytecode_flag():
    result=startup_inspection('parse')
    assert result['dont_write_bytecode'] and not result['bytecode_created'],result
    return result

def main():
    record('fetch_blocked_DNS_no_HTTP_attempt',dns_block)
    record('fetch_ack_each_redirect',ack_boundary)
    record('fetch_second_ack_refused',lambda:ack_boundary(True))
    for kind in ('parse','fetch'):
        for bound in ('wall','lease','stop'):
            record(kind+'_blocked_heartbeat_'+bound,lambda kind=kind,bound=bound:blocked(kind,'heartbeat',bound))
            record(kind+'_final_heartbeat_'+bound,lambda kind=kind,bound=bound:blocked(kind,'heartbeat',bound,True))
        for state in ('false','stop','exception'):
            record(kind+'_final_'+state,lambda kind=kind,state=state:final_refusal(kind,state))
        record(kind+'_RSS_real_sampling',lambda kind=kind:rss_case(kind))
        record(kind+'_killpg_error_direct_fallback',lambda kind=kind:killpg_fault(kind))
        record(kind+'_cleanup_remove_error',lambda kind=kind:remove_fault(kind))
        record(kind+'_cleanup_close_error',lambda kind=kind:close_fault(kind))
        record(kind+'_startup_minimal_env_I_closefds',lambda kind=kind:startup_inspection(kind))
    for bound in ('wall','lease','stop'):
        record('fetch_blocked_admission_'+bound,lambda bound=bound:blocked('fetch','admission',bound))
    for mode,expected in [('control_over','resource_limit'),('raw_over','resource_limit'),('pipeline','fetch_failed'),('wrong_sequence','fetch_failed'),('wrong_attempt_url','fetch_failed'),('partial_attempt','success'),('duplicate_done_key','fetch_failed'),('tamper_after_done','fetch_failed'),('trailing_record','fetch_failed'),('child_stderr','success')]:
        record('fetch_protocol_'+mode,lambda mode=mode,expected=expected:simple('fetch',mode,expected))
    for key,value in [('raw_size',4),('raw_sha256','0'*64),('resolved_uri','https://source.fixture.test/not-admitted'),('attempts',2),('redirects',1),('media_type','application/octet-stream'),('fetched_at','2026-02-31T00:00:00Z')]:
        record('fetch_done_'+key,lambda key=key,value=value:simple('fetch','fake_success','fetch_failed',dict(changes={key:value})))
    for mode,expected in [('parse_over','resource_limit'),('parse_duplicate','parse_failed'),('parse_trailer','parse_failed'),('parse_stderr','success')]:
        record(mode,lambda mode=mode,expected=expected:simple('parse',mode,expected))
    for key,value in [('text','e\u0301'),('title','x'*201),('page_count',True),('media_type','application/pdf'),('parser_version','secret value')]:
        record('parse_done_'+key,lambda key=key,value=value:simple('parse','parse_success','parse_failed',dict(changes={key:value})))
    for size in (0,20*1024**2):
        record('fetch_raw_exact_'+str(size),lambda size=size:simple('fetch','fake_success',options=dict(body_size=size)))
    record('parse_bytecode_setting_effective',bytecode_flag)
    summary=dict(total=len(RESULTS),passed=sum(x['passed'] for x in RESULTS),failed=[x['name'] for x in RESULTS if not x['passed']])
    (ROOT/'process-results.json').write_text(json.dumps(dict(summary=summary,results=RESULTS),indent=2)+'\n')
    print('SUMMARY '+json.dumps(summary),flush=True)
    return bool(summary['failed'])

if __name__=='__main__':raise SystemExit(main())
