"""Read base loose objects without invoking Git or changing repository metadata."""
import ast
import difflib
import hashlib
import json
from pathlib import Path
import sys
import tomllib
import zlib

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
LABEL = sys.argv[1] if len(sys.argv) > 1 else '01'
BASE = 'd9a48c9a009202ef16ef1e62dfbd6d5ff1274714'

def object_bytes(oid):
    raw = zlib.decompress((ROOT / '.git/objects' / oid[:2] / oid[2:]).read_bytes())
    assert hashlib.sha1(raw).hexdigest() == oid
    header, body = raw.split(b'\0', 1)
    assert int(header.split()[1]) == len(body)
    return body

def tree(oid, prefix=''):
    raw = object_bytes(oid)
    rows = {}
    pos = 0
    while pos < len(raw):
        end = raw.index(b'\0', pos)
        mode, name = raw[pos:end].decode().split(' ', 1)
        child = raw[end+1:end+21].hex()
        pos = end + 21
        path = prefix + name
        if mode == '40000':
            rows.update(tree(child, path + '/'))
        else:
            rows[path] = child
    return rows

files = tree(object_bytes(BASE).splitlines()[0].decode().split()[1])
changes = []
old_evidence = []
sha = lambda data: hashlib.sha256(data).hexdigest()
for path, oid in files.items():
    current = ROOT / path
    old = object_bytes(oid)
    if not current.exists():
        changes.append({'path': path, 'status': 'missing'})
        continue
    now = current.read_bytes()
    if now != old:
        changes.append({'path': path, 'base_sha256': sha(old), 'current_sha256': sha(now)})
    if path.startswith('evals/'):
        old_evidence.append({'path': path, 'unchanged': now == old, 'sha256': sha(now)})
new_code = []
for directory in ['packages', 'apps', 'scripts', 'tests']:
    for path in (ROOT / directory).rglob('*'):
        if not path.is_file() or any(p in {'__pycache__', 'node_modules', 'dist', '.vite', '.cache'} for p in path.parts):
            continue
        rel = str(path.relative_to(ROOT))
        if rel not in files:
            new_code.append(rel)

pp_old = tomllib.loads(object_bytes(files['pyproject.toml']).decode())
pp_new = tomllib.loads((ROOT / 'pyproject.toml').read_text())
old_version = pp_old['project'].pop('version')
new_version = pp_new['project'].pop('version')
lock_old = tomllib.loads(object_bytes(files['uv.lock']).decode())
lock_new = tomllib.loads((ROOT / 'uv.lock').read_text())
for lock in [lock_old, lock_new]:
    for package in lock['package']:
        if package['name'] == 'voice-knowledge-assistant':
            package.pop('version')

diffs = []
for change in changes:
    path = change['path']
    if not path.startswith('evals/') and path != 'uv.lock' and (ROOT / path).exists():
        diffs.extend(difflib.unified_diff(object_bytes(files[path]).decode().splitlines(True), (ROOT / path).read_text().splitlines(True), fromfile=BASE + '/' + path, tofile='working/' + path))

report = {
    'base_commit': BASE,
    'branch_head_file': (ROOT / '.git/HEAD').read_text().strip(),
    'method': 'Read-only verified SHA1 loose-object traversal; no git commands or repository mutations',
    'tracked_changes': changes,
    'new_code_or_test_files': sorted(new_code),
    'old_evidence_files_checked': len(old_evidence),
    'all_old_evidence_unchanged': all(row['unchanged'] for row in old_evidence),
    'old_evidence_checks': old_evidence,
    'version': {'old': old_version, 'new': new_version},
    'pyproject_equal_except_version': pp_old == pp_new,
    'lock_equal_except_project_version': lock_old == lock_new,
}
(OUT / f'scope-audit-{LABEL}.json').write_text(json.dumps(report, indent=2) + '\n')
(OUT / f'base-diff-{LABEL}.txt').write_text(''.join(diffs))
print(json.dumps({k: v for k, v in report.items() if k != 'old_evidence_checks'}, indent=2))
print(''.join(diffs))
