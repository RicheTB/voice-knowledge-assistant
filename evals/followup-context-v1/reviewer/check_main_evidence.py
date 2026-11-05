import hashlib
import json
from pathlib import Path

root=Path(__file__).resolve().parents[3]
out=Path(__file__).resolve().parent
folder=root/'evals/followup-context-v1/main'
old=json.loads((root/'evals/synthetic-scenarios-v1/main/run-03.json').read_text())
current=json.loads((folder/'scenario-01.json').read_text())
manifest=json.loads((folder/'inputs-01.json').read_text())
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
checks={path:sha(root/path)==value for path,value in manifest['source_sha256'].items()}
assert all(checks.values()), [p for p,v in checks.items() if not v]
for name in ['corpus','cases']:
    assert current[name+'_sha256']==old[name+'_sha256']==sha(root/f'evals/synthetic-scenarios-v1/{name}.json')
assert current['assets_sha256']==old['assets_sha256']==sha(root/'evals/bge-m3-cpu-v1/assets.json')
assert current['profile_id']==old['profile_id']
assert current['status']=='passed'
assert current['model_approval'] is False
assert current['retrieval_quality_approved'] is False
assert len(current['retrieval']['cases'])==16
followups={}
for name in ['q12','q13']:
    row=next(r for r in current['retrieval']['cases'] if r['id']==name)
    oldrow=next(r for r in old['retrieval']['cases'] if r['id']==name)
    assert row['previous_context_used'] is True
    assert row['query']==row['previous_question']+'\n追问：'+next(c for c in json.loads((root/'evals/synthetic-scenarios-v1/cases.json').read_text())['cases'] if c['id']==name)['question']
    assert row['context_limitations']==[]
    followups[name]={'previous_context_used':row['previous_context_used'],'previous_context_used_DEV016':oldrow['previous_context_used'],'query':row['query'],'recall_at_5':row['recall_at_5'],'reciprocal_rank':row['reciprocal_rank']}
report={'status':'passed','review_basis':'Main completed real-BGE evidence, independently inspected; no reviewer BGE repeat','source_manifest_checks':checks,'profile_id':current['profile_id'],'assets_sha256':current['assets_sha256'],'status_scope':current['status_scope'],'model_approval':current['model_approval'],'retrieval_quality_approved':current['retrieval_quality_approved'],'retrieval_summary':current['retrieval']['summary'],'followups':followups,'limits':current['limits'],'worker':current['worker'],'chat_contracts':current['chat_contracts'],'evidence_sha256':{p.name:sha(p) for p in folder.iterdir() if p.is_file()}}
(out/'main-evidence-review-01.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:v for k,v in report.items() if k not in ['source_manifest_checks','chat_contracts','evidence_sha256']},ensure_ascii=False,indent=2))
