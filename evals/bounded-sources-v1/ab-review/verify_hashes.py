import hashlib
import json
from pathlib import Path
import subprocess

repo = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
root = Path('/private/tmp/vka-dev014-review-ab')
expected = {
    'packages/core/vka_core/source_extract.py': '8e8e43ff1e1b2200ad6dcb4f20d80728c1445d47bf895d3d157d7e8589a9bd43',
    'packages/core/vka_core/source_parser.py': '73e514008d7b75dc23f251ec23484367ffdd3a6e55c80ee77496c6e0ea325752',
    'packages/core/vka_core/source_fetch.py': 'a8ee276f2c538b2b2c6399f9d731e30e83d17e29ce0b754b7f969b01208a93e8',
    'tests/test_source_extract.py': '82057669f1992f0ef22f92dd4da77b8e8e95bcd5722bafe864d7914b431ddf9d',
    'tests/test_source_parser.py': '5286eaf22d1d583de02e9984b7ceb2a253557fdd97e8343f86344338bd4f657f',
    'tests/helpers/dev014_pdf.py': 'e34f21c7e917427f98d284b7d30738fb6fd1211ae9ad55c724475319aa686cb0',
    'tests/test_source_fetch.py': '53a8c0e30d44ffbd013df3cecf0a02eb981fa6e3e9d5f64cdd1ca3ad0a6ae951',
}
files = []
for path, sha in expected.items():
    raw = (repo / path).read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    files.append(dict(path=path, sha256=actual, bytes=len(raw), receipt_match=actual == sha))
    assert actual == sha, path
def git(*args):
    return subprocess.check_output(['git', *args], cwd=repo, env={'PATH':'/usr/bin:/bin', 'GIT_OPTIONAL_LOCKS':'0'}, text=True).strip()
result = dict(branch=git('branch','--show-current'), head=git('rev-parse','HEAD'), files=files)
assert result['branch'] == 'task/DEV-014-bounded-sources'
assert result['head'] == '6c32ff60c874444d841ec367a474d2c1e430dbf1'
(root / 'frozen-hashes.json').write_text(json.dumps(result, indent=2)+'\n')
print(json.dumps(result, indent=2))
