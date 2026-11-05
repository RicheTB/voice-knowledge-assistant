"""Run only migration regression and predecessor probes in owned PG runner."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
FILES = [
    'packages/core/vka_core/chat_store.py', 'packages/core/vka_core/conversation_digest.py',
    'packages/core/vka_core/chat_contracts.py', 'packages/core/vka_core/grounded_chat.py',
    'packages/core/vka_core/agent_runtime.py', 'packages/core/vka_core/authorized_chat.py',
    'packages/core/vka_core/vector_sql/001_vectors.sql', 'packages/core/vka_core/vector_sql/002_index_lifecycle.sql',
    'tests/integration/test_conversation_digest_pg.py', 'tests/integration/test_chat_store_pg.py',
    'tests/integration/conftest.py', 'scripts/test_pg_queue.py',
    'evals/conversation-digest-v1/reviewer/test_independent_pg.py',
    'evals/conversation-digest-v1/reviewer/conftest.py',
]

def hashes():
    return {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in FILES}

if len(sys.argv) > 1 and sys.argv[1] == 'child':
    spec = importlib.util.spec_from_file_location('owned_runner', ROOT / 'scripts/test_pg_queue.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    original = subprocess.run
    def selected(cmd, *args, **kwargs):
        if isinstance(cmd, list) and cmd[1:3] == ['-m', 'pytest']:
            cmd = [sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-vv',
                   'tests/integration/test_conversation_digest_pg.py::test_migrated_revision_zero_scope_with_sources_is_not_source_free',
                   'evals/conversation-digest-v1/reviewer/test_independent_pg.py']
            print('SELECTED_COMMAND=' + json.dumps(cmd), flush=True)
        return original(cmd, *args, **kwargs)
    subprocess.run = selected
    sys.argv = ['scripts/test_pg_queue.py']
    raise SystemExit(runner.main())

before = hashes()
env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('VKA_', 'PG'))}
env['PATH'] = '/opt/homebrew/opt/postgresql@17/bin:' + env.get('PATH', '')
env['PYTHONDONTWRITEBYTECODE'] = '1'
env['PYTEST_ADDOPTS'] = '-p no:cacheprovider'
cmd = [sys.executable, '-B', str(Path(__file__).resolve()), 'child']
with (OUT / 'pg-newton-final2-rerun.log').open('x') as log:
    log.write('COMMAND=' + json.dumps(cmd) + '\n')
    log.flush()
    run = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
after = hashes()
record = {'command': cmd, 'returncode': run.returncode, 'before': before, 'after': after,
          'changed_during_run': [p for p in before if before[p] != after[p]]}
(OUT / 'hashes-newton-final2-rerun.json').write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps({'returncode': run.returncode, 'changed_during_run': record['changed_during_run']}))
raise SystemExit(run.returncode)
