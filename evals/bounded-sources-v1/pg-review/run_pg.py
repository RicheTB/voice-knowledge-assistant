import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path('/private/tmp/vka-dev014-review-pg')
PYTHON = '/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python'
env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('VKA_', 'PG'))}
env.pop('PYTHONPATH', None)
env.update(PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(BASE), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
root = Path(tempfile.mkdtemp(prefix='vka-pg-', dir=BASE))
root.chmod(0o700)
sock = root/'socket'; sock.mkdir(mode=0o700)
(root/'DEV002_TEST_CLUSTER').touch(mode=0o600)
data = root/'data'
started = False
try:
    print(subprocess.check_output(['postgres','--version'], text=True).strip(), flush=True)
    subprocess.run(['initdb','-D',str(data),'-U','vka_test','-A','trust','--no-locale','-E','UTF8'], env=env, check=True, capture_output=True, timeout=60)
    with (data/'postgresql.conf').open('a') as f:
        f.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{sock}'\nunix_socket_permissions = 0700\nmax_connections = 30\n")
    subprocess.run(['pg_ctl','-D',str(data),'-l',str(root/'postgres.log'),'-w','start'], env=env, check=True, capture_output=True, timeout=30)
    started = True
    env.update(PGTEST_DSN=f'host={sock} user=vka_test dbname=postgres connect_timeout=3', PGTEST_CLUSTER_ROOT=str(root))
    cmd=[PYTHON,'-B','-m','pytest','-p','no:cacheprovider','--basetemp',str(root/'pytest'),'-ra','-vv',*sys.argv[1:]]
    if env.get('REVIEW_WRITE_FENCE') == '1':
        profile='(version 1)(allow default)(deny file-write* (require-not (subpath "/private/tmp/vka-dev014-review-pg")))(allow file-write* (literal "/dev/null"))'
        cmd=['/usr/bin/sandbox-exec','-p',profile,*cmd]
    print('COMMAND:',repr(cmd),flush=True)
    result=subprocess.run(cmd,env=env,cwd=BASE,timeout=300)
    raise SystemExit(result.returncode)
except subprocess.CalledProcessError as exc:
    print('COMMAND FAILED:', exc.cmd, flush=True)
    print((exc.stderr or b'').decode(errors='replace'), flush=True)
    raise
finally:
    if started or (data/'postmaster.pid').exists():
        stopped=subprocess.run(['pg_ctl','-D',str(data),'-m','fast','-w','stop'],env=env,capture_output=True,timeout=30)
        if stopped.returncode:
            raise RuntimeError(f'Owned PG stop failed; retained {root}')
    shutil.rmtree(root)
    print(f'CLEANED: {root}',flush=True)
