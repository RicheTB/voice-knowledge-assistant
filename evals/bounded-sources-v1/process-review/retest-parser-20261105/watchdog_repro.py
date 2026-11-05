"""Actual worker + blocked parent heartbeat + persistent fstat failure."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from vka_core import source_supervisor as parse, fetch_supervisor as fetch

ROOT=Path('/private/tmp/vka-dev014-review-process/retest-parser-20261105')
def probe(module):
    is_fetch=module is fetch
    name='fetch' if is_fetch else 'parse'
    case=ROOT/('fstat-'+name)
    case.mkdir(exist_ok=True)
    children=[]
    owned=[]
    output_fd=[]
    entered, release, fault=threading.Event(),threading.Event(),threading.Event()
    calls=[]
    outcomes=[]
    start=time.monotonic()
    original_mkdtemp=tempfile.mkdtemp
    def temporary(**kw):
        path=original_mkdtemp(dir=case,**kw)
        owned.append(path)
        return path
    def spawn(*args):
        if is_fetch:
            output,raw,cwd=args
            inp=subprocess.PIPE
        else:
            inp,output,media,cwd=args
        output_fd.append(output.fileno())
        child=subprocess.Popen([sys.executable,'-I','-B','-c','import time; time.sleep(30)'],
            stdin=inp,stdout=output,stderr=subprocess.DEVNULL,cwd=cwd,
            start_new_session=True,close_fds=True,env={'PATH':'/usr/bin:/bin'})
        children.append(child)
        return child
    def heartbeat():
        calls.append(time.monotonic()-start)
        if len(calls)==2:
            entered.set()
            release.wait(3)
        return True
    original_fstat=os.fstat
    def fstat(fd):
        if fault.is_set() and fd in output_fd and threading.current_thread().name in ('vka-source-watchdog','vka-fetch-watchdog'):
            raise OSError('SYNTHETIC_SECRET_STORAGE_PATH')
        return original_fstat(fd)
    def run():
        try:
            if is_fetch:
                module.fetch_supervised('https://source.fixture.test/',allowed_hosts=['source.fixture.test'],
                    on_attempt=lambda u:True,heartbeat=heartbeat,stop=threading.Event(),wall_seconds=.4)
            else:
                module.parse_source(b'synthetic','text/plain',heartbeat,threading.Event(),wall_seconds=.4)
            outcomes.append('success')
        except Exception as exc:
            outcomes.append(getattr(exc,'code',type(exc).__name__))
    err=io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(tempfile,'mkdtemp',temporary))
        stack.enter_context(patch.object(module,'HEARTBEAT_SECONDS',.01))
        stack.enter_context(patch.object(module,'_start_downloader' if is_fetch else '_start_parser',spawn))
        stack.enter_context(patch.object(os,'fstat',fstat))
        stack.enter_context(contextlib.redirect_stderr(err))
        parent=threading.Thread(target=run,name='review-parent')
        parent.start()
        try:
            assert entered.wait(2)
            fault.set()
            # Hold parent past its .4s deadline. No fake monotonic or fake RSS.
            threading.Event().wait(.55)
            observed=dict(parent_blocked=parent.is_alive(),child_alive=children[0].poll() is None,
                elapsed_s=round(time.monotonic()-start,3), watchdogs_alive=[t.name for t in threading.enumerate() if t.name in ('vka-source-watchdog','vka-fetch-watchdog')])
        finally:
            release.set()
            parent.join(4)
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait(2)
    assert not parent.is_alive()
    observed.update(module=name,outcomes=outcomes,child_returncode=children[0].returncode,
        cleanup_removed=all(not Path(p).exists() for p in owned),stderr=err.getvalue(),
        leaked_marker='SYNTHETIC_SECRET_STORAGE_PATH' in err.getvalue())
    return observed

if __name__=='__main__':
    result=[probe(parse),probe(fetch)]
    (ROOT/'watchdog-fstat-results.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
    raise SystemExit(1 if any(x['child_alive'] or x['leaked_marker'] or not x['cleanup_removed'] for x in result) else 0)
