import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import hashlib
import json

OUT = Path('/private/tmp/vka-dev014-review-http')
REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
PG = Path('/opt/homebrew/opt/postgresql@17/bin')
root = Path(tempfile.mkdtemp(prefix='vka-pg-dev014-review-http-', dir='/private/tmp'))
root.chmod(0o700)
(root/'socket').mkdir(mode=0o700)
(root/'DEV002_TEST_CLUSTER').touch(mode=0o600)
env = dict(PATH=f'{PG}:/usr/bin:/bin', HOME=str(OUT), TMPDIR=str(OUT), PYTHONDONTWRITEBYTECODE='1', LC_ALL='C', LANG='C')
started = False
paths=['apps/api/vka_api/source_routes.py','tests/test_source_routes.py','packages/core/vka_core/config.py','apps/api/vka_api/main.py','apps/api/vka_api/local_http.py','packages/core/vka_core/source_worker.py','apps/worker/vka_worker/main.py','tests/test_source_http_limits.py','tests/integration/test_source_pipeline_pg.py','packages/core/vka_core/source_jobs.py','packages/core/vka_core/import_jobs.py']
def snapshot(name):
    data={p:hashlib.sha256((REPO/p).read_bytes()).hexdigest() for p in paths}
    (OUT/name).write_text(json.dumps(data,indent=2)+'\n')
snapshot('hashes-before.json')
def run(cmd, name, timeout=120):
    result = subprocess.run(list(map(str,cmd)), env=env, cwd=OUT, capture_output=True, text=True, timeout=timeout)
    (OUT/f'{name}.log').write_text(result.stdout+result.stderr)
    print(name, 'exit', result.returncode, result.stdout[-2000:], result.stderr[-500:], flush=True)
    result.check_returncode()
    return result
try:
    run([PG/'initdb', '-D', root/'data', '-U', 'vka_test', '-A', 'trust', '--no-locale', '-E', 'UTF8'], 'initdb')
    with (root/'data/postgresql.conf').open('a') as f:
        f.write(f"\nlisten_addresses = ''\nunix_socket_directories = '{root/'socket'}'\nunix_socket_permissions=0700\nmax_connections=30\n")
    run([PG/'pg_ctl','-D',root/'data','-l',root/'postgres.log','-w','start'], 'pg-start')
    started = True
    env.update(PGTEST_DSN=f'host={root}/socket user=vka_test dbname=postgres connect_timeout=3', PGTEST_CLUSTER_ROOT=str(root))
    run([sys.executable,'-B','-m','pytest','-q','-p','no:cacheprovider',f'--basetemp={OUT}/pytest-pipeline',REPO/'tests/integration/test_source_pipeline_pg.py'], 'pipeline')
    run([sys.executable,'-B','-m','pytest','-q','-p','no:cacheprovider',f'--basetemp={OUT}/pytest-independent',OUT/'test_independent.py'], 'independent')
finally:
    if (root/'postgres.log').exists():
        shutil.copyfile(root/'postgres.log',OUT/'postgres-latest.log')
        if not started:
            print((root/'postgres.log').read_text(),flush=True)
    if started:
        result = subprocess.run([str(PG/'pg_ctl'),'-D',str(root/'data'),'-m','immediate','-w','stop'],env=env,cwd=OUT,capture_output=True,text=True,timeout=30)
        (OUT/'pg-stop.log').write_text(result.stdout+result.stderr)
        if result.returncode:
            print('STOP FAILED; preserve',root,flush=True)
            raise SystemExit(3)
    shutil.rmtree(root)
    snapshot('hashes-after.json')
    print('owned PG stopped and removed',root,flush=True)
