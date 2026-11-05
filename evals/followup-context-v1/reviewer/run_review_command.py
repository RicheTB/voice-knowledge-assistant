import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[3]
out = Path(__file__).resolve().parent
kind = sys.argv[1]
commands = {
    'offline-01': ['.venv/bin/python', '-m', 'pytest', '-p', 'no:cacheprovider', 'tests/test_followup_query.py', 'tests/test_scenario_smoke.py', '-q', '-rs'],
    'pg-01': ['.venv/bin/python', 'scripts/test_pg_queue.py'],
}
cmd = commands[kind]
env = os.environ.copy()
env['PYTHONDONTWRITEBYTECODE'] = '1'
overrides = {'PYTHONDONTWRITEBYTECODE': '1'}
if kind.startswith('pg'):
    env['PYTEST_ADDOPTS'] = '-k followup_context'
    env['PATH'] = '/opt/homebrew/opt/postgresql@17/bin:' + env['PATH']
    overrides.update(PYTEST_ADDOPTS=env['PYTEST_ADDOPTS'], PATH='/opt/homebrew/opt/postgresql@17/bin:$PATH')
paths = ['packages/core/vka_core/chat_contracts.py', 'packages/core/vka_core/grounded_chat.py', 'packages/core/vka_core/chat_store.py', 'tests/test_followup_query.py', 'tests/test_scenario_smoke.py', 'tests/integration/test_followup_context_pg.py', 'scripts/test_pg_queue.py', 'evals/synthetic-scenarios-v1/corpus.json', 'evals/synthetic-scenarios-v1/cases.json', 'pyproject.toml', 'uv.lock']
def hashes():
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths}
receipt = {'command': cmd, 'cwd': str(root), 'environment_overrides': overrides, 'reviewer_session_id': os.environ.get('CODEX_THREAD_ID'), 'reviewer_model': 'GPT-6 (developer-declared); exact variant/parameters not exposed', 'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'source_sha256_before': hashes()}
with (out / (kind + '.txt')).open('x') as log:
    result = subprocess.run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
receipt.update(exit_code=result.returncode, finished_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), source_sha256_after=hashes())
(out / (kind + '-command.json')).write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps({'command': cmd, 'exit_code': result.returncode, 'log': str(out / (kind + '.txt'))}))
print((out / (kind + '.txt')).read_text()[-14000:])
sys.exit(result.returncode)
