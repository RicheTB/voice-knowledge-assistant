"""Read-only handoff hash check; no Git, network, dependency or BM access."""
import hashlib
import json
from pathlib import Path

ROOT = Path('/private/tmp/vka-dev014-ab-fixes')
REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
baseline = json.loads((ROOT / 'baseline-manifest.json').read_text())
frozen = json.loads((ROOT / 'frozen-hashes.json').read_text())
for relative, expected in frozen.items():
    assert hashlib.sha256((REPO / relative).read_bytes()).hexdigest() == expected['sha256'], relative
for path, expected in baseline.items():
    if Path(path).is_absolute():
        assert hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected['sha256'], path
original = Path('/private/tmp/vka-dev014-review-ab/probes.py').read_text()
assert (ROOT / 'probes.py').read_text() == original.replace('/private/tmp/vka-dev014-review-ab', str(ROOT))
print(json.dumps({'frozen_repository_files': len(frozen), 'original_probe_and_runner_unchanged': True,
                  'probe_copy_only_ROOT_changed': True, 'status': 'hashes_match'}, indent=2))
