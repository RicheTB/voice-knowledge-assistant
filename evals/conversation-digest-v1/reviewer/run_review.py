"""Record exact commands/hashes; existing runner owns every PG lifecycle action."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent


def hashes():
    paths = list((ROOT / 'packages/core/vka_core').rglob('*.py'))
    paths += list((ROOT / 'tests').rglob('*.py'))
    paths += [ROOT / x for x in ('AGENTS.md', 'CONTRIBUTING.md', 'ARCHITECTURE.md',
              'docs/tasks/DEV-020.md', 'scripts/test_pg_queue.py', 'pyproject.toml', 'uv.lock')]
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)}


def main():
    mode = sys.argv[1]
    if mode == 'pg-child':
        spec = importlib.util.spec_from_file_location('owned_runner', ROOT / 'scripts/test_pg_queue.py')
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        original = subprocess.run
        def selected(cmd, *args, **kwargs):
            if isinstance(cmd, list) and cmd[1:3] == ['-m', 'pytest']:
                cmd = [sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-vv',
                       'tests/integration/test_chat_store_pg.py',
                       'tests/integration/test_grounded_chat_pg.py',
                       'tests/integration/test_billing_pg.py',
                       'tests/integration/test_conversation_digest_pg.py',
                       str(OUT / 'test_independent_pg.py')]
                print('SELECTED_COMMAND=' + json.dumps(cmd), flush=True)
            try:
                return original(cmd, *args, **kwargs)
            except subprocess.CalledProcessError as error:
                print('SUBPROCESS_STDOUT', error.stdout, flush=True)
                print('SUBPROCESS_STDERR', error.stderr, flush=True)
                raise
        subprocess.run = selected
        sys.argv = ['scripts/test_pg_queue.py']
        return runner.main()
    stem = mode + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    before = hashes()
    if mode == 'pg':
        cmd = [sys.executable, '-B', str(Path(__file__).resolve()), 'pg-child']
    elif mode == 'offline':
        cmd = [sys.executable, '-B', '-m', 'pytest', '-p', 'no:cacheprovider', '-vv',
               str(OUT / 'test_independent_offline.py'), 'tests/test_conversation_digest.py',
               'tests/test_agent_runtime.py', 'tests/test_authorized_chat.py',
               'tests/test_grounded_chat.py', 'tests/test_chat_store.py']
    else:
        raise ValueError(mode)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('VKA_', 'PG'))}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTEST_ADDOPTS'] = '-p no:cacheprovider'
    with (OUT / (stem + '.log')).open('x') as log:
        log.write('COMMAND=' + json.dumps(cmd) + '\n')
        log.flush()
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    after = hashes()
    record = dict(command=cmd, cwd=str(ROOT), returncode=result.returncode,
                  log=stem + '.log', before=before, after=after,
                  changed_during_run=[p for p in before if before[p] != after.get(p)])
    (OUT / (stem + '.json')).write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps({k: v for k, v in record.items() if k not in ('before', 'after')}))
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
