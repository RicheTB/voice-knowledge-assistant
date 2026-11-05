import ast
import hashlib
import json
from pathlib import Path
ROOT=Path('/private/tmp/vka-dev014-review-process')
REPO=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OLD=Path('/private/tmp/vka-dev014-review-ab')
FIX=Path('/private/tmp/vka-dev014-ab-fixes')
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
frozen=json.loads((FIX/'frozen-hashes.json').read_text())
for name,value in frozen.items():assert sha(REPO/name)==value['sha256'],name
original=json.loads((OLD/'frozen-hashes.json').read_text())['files']
for row in original:assert sha(FIX/'baseline'/row['path'])==row['sha256'],row['path']
old_manifest=json.loads((OLD/'evidence-manifest.json').read_text())['files']
for name in ('REVIEW.md','probes.py','run_existing.py','results-final.json'):
    assert sha(OLD/name)==old_manifest[name]['sha256'],name
ast_results=[]
for name in ('tests/test_source_extract.py','tests/test_source_fetch.py','tests/helpers/dev014_pdf.py'):
    def definitions(path):
        return {x.name:ast.dump(x,include_attributes=False) for x in ast.parse(path.read_text()).body if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
    old,new=definitions(FIX/'baseline'/name),definitions(REPO/name)
    changed=[key for key in old if old[key]!=new.get(key)]
    assert not changed,(name,changed)
    ast_results.append(dict(file=name,original_definitions=len(old),added_definitions=len(new)-len(old),changed_original=[]))
process_names=['source_supervisor','source_downloader','fetch_supervisor']
process={p:sha(REPO/p) for n in process_names for p in (f'packages/core/vka_core/{n}.py',f'tests/test_{n}.py')}
oldprocess=json.loads((ROOT/'existing-hashes.json').read_text())['before']
assert all(value==oldprocess[p] for p,value in process.items())
result=dict(ab_frozen=frozen,process_frozen=process,original_tests_ast=ast_results,original_artifacts_unchanged=True,
    old_parser_unchanged=sha(REPO/'packages/core/vka_core/source_parser.py')==sha(FIX/'baseline/packages/core/vka_core/source_parser.py'),
    old_parser_tests_unchanged=sha(REPO/'tests/test_source_parser.py')==sha(FIX/'baseline/tests/test_source_parser.py'))
(ROOT/'verification-final.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
