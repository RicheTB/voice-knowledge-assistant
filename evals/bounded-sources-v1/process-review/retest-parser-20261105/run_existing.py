import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path('/private/tmp/vka-dev014-review-process/retest-parser-20261105')
REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
os.environ.clear()
os.environ.update(PATH='/usr/bin:/bin', LANG='C.UTF-8', TMPDIR=str(ROOT), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1', PYTHONDONTWRITEBYTECODE='1')
original_popen = subprocess.Popen

class ReadOnlyPopen(original_popen):
    def __init__(self, args, *a, **kw):
        if isinstance(args, (list,tuple)) and str(args[0]) == sys.executable and '-B' not in args:
            args = [args[0], '-B', *args[1:]]
        super().__init__(args, *a, **kw)

subprocess.Popen = ReadOnlyPopen

def audit(event,args):
    paths=[]
    if event in ('socket.connect','socket.getaddrinfo'):
        raise RuntimeError('Real network forbidden')
    if event=='open' and args[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND):
        paths=[args[0]]
    elif event in ('os.mkdir','os.remove','os.rmdir','os.chmod'):
        paths=[args[0]]
    elif event in ('os.rename','os.link','os.symlink'):
        paths=args[:2]
    for path in paths:
        if isinstance(path,(str,bytes,os.PathLike)):
            p=Path(os.fsdecode(path)).resolve()
            if p != Path('/dev/null') and p != ROOT and ROOT not in p.parents:
                raise RuntimeError('Out-of-scope write: '+str(p))

sys.addaudithook(audit)
paths = [f'packages/core/vka_core/{n}.py' for n in ('source_supervisor','source_downloader','fetch_supervisor','source_extract','source_parser','source_fetch','local_encoding')]
paths += [f'tests/test_{n}.py' for n in ('source_supervisor','source_downloader','fetch_supervisor')]
def hashes():
    return {p:hashlib.sha256((REPO/p).read_bytes()).hexdigest() for p in paths}
before = hashes()
import pytest
rc=pytest.main(['-p','no:cacheprovider','--basetemp='+str(ROOT/'existing-tmp'),
    '--log-file='+str(ROOT/'existing-pytest.log'),'-q',
    *[str(REPO/f'tests/test_{n}.py') for n in ('source_supervisor','source_downloader','fetch_supervisor')]])
(ROOT/'existing-hashes.json').write_text(json.dumps(dict(before=before,after=hashes(),exit=rc),indent=2)+'\n')
raise SystemExit(rc)
