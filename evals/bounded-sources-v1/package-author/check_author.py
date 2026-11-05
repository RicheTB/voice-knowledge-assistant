import errno
import hashlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

repo = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
script = repo / 'scripts/verify_source_package.py'
module = runpy.run_path(str(script))
evidence = Path('/private/tmp/vka-dev014-package-author')
results = {}
for name in ('NO_IO', 'LAUNCHER', 'INSTALL_PROBE', 'APP_PROBE', 'PARSER_PROBE'):
    code = module[name]
    if name in ('INSTALL_PROBE', 'APP_PROBE', 'PARSER_PROBE'):
        code = module['NO_IO'] + code
    compile(code, name, 'exec')
results['embedded_programs_compile'] = True
with tempfile.TemporaryDirectory(dir=evidence, prefix='guards-') as temp:
    root = Path(temp)
    existing = root / 'existing.json'
    existing.write_text('retained evidence\n')
    before = existing.read_bytes()
    dangling = root / 'dangling.json'
    dangling.symlink_to(root / 'missing-target')
    targets = ['relative.json', str(existing), str(dangling), str(root / 'absent/new.json')]
    commands = []
    for target in targets:
        argv = [sys.executable, '-I', str(script), '--report', target]
        proc = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=5)
        assert proc.returncode == 2 and 'new absolute path' in proc.stderr
        commands.append(dict(argv=argv, returncode=proc.returncode, stderr=proc.stderr))
    assert existing.read_bytes() == before and dangling.is_symlink()
    assert not (root / 'missing-target').exists()
    results['report_path_rejections'] = commands
    report = {'commands': []}
    env = {'PATH': '/usr/bin:/bin'}
    runner = module['Commands'](report, env, root)
    try:
        runner.run('owned-timeout', [sys.executable, '-I', '-c',
            'import os,time; print(os.getpid(), flush=True); time.sleep(20)'], timeout=0.2)
    except RuntimeError as exc:
        assert str(exc) == 'owned-timeout timed out'
    else:
        raise AssertionError('timeout accepted')
    record = report['commands'][0]
    assert record['timed_out'] and record['returncode'] is not None
    pid = int(record['stdout'])
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pass
    else:
        raise AssertionError('timed out child remains')
    results['owned_timeout_reaped'] = record
with (evidence / 'author-checks.json').open('x') as output:
    json.dump(results, output, indent=2)
    output.write('\n')
print('PASS: embedded syntax, four exclusive-report guards, owned timeout reaping')
