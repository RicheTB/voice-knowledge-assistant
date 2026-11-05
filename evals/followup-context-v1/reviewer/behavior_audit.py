"""Independent exact-query checks against frozen cases, without editing product tests."""
import ast
import hashlib
import json
from pathlib import Path
import sys
import zlib
from vka_core.chat_contracts import AnswerError, question_text, retrieval_query

root = Path(__file__).resolve().parents[3]
out = Path(__file__).resolve().parent
sys.path.insert(0, str(root / 'scripts'))
from scenario_smoke import load_dataset, query_context

def obj(oid):
    return zlib.decompress((root / '.git/objects' / oid[:2] / oid[2:]).read_bytes()).split(b'\0',1)[1]
# Resolve only the base contracts blob through the immutable tree.
oid=obj('d9a48c9a009202ef16ef1e62dfbd6d5ff1274714').splitlines()[0].decode().split()[1]
for name in ['packages','core','vka_core','chat_contracts.py']:
    raw=obj(oid); pos=0
    while pos<len(raw):
        end=raw.index(b'\0',pos)
        _, entry=raw[pos:end].decode().split(' ',1)
        value=raw[end+1:end+21].hex(); pos=end+21
        if entry==name:
            oid=value; break
    else:
        raise AssertionError(name)
base=ast.parse(obj(oid).decode())
function=next(n for n in base.body if isinstance(n,ast.FunctionDef) and n.name=='retrieval_query')
namespace={'question_text':question_text}
exec(compile(ast.Module(body=[function],type_ignores=[]),'<base retrieval_query>','exec'),namespace)
old=namespace['retrieval_query']
_,cases,digests=load_dataset()
checks=[]
for ident in ['q12','q13']:
    case=next(c for c in cases if c['id']==ident)
    history=[{'role':'user','text':case['previous_question']}]
    before=old(case['question'],history)
    after=retrieval_query(case['question'],history)
    expected=case['previous_question']+'\n追问：'+case['question']
    assert after==expected
    assert query_context(case)['previous_context_used'] is True
    checks.append({'id':ident,'base_query':before,'current_query':after,'base_used_context':before!=case['question'],'current_used_context':True})
    if ident=='q13':
        assert before==case['question']

bad=[None,42,'',' '*10,'a'*2001,'a\x00b','a\ud800b']
for value in bad:
    try:
        retrieval_query(value,[])
    except AnswerError as exc:
        assert exc.code=='invalid_request'
    else:
        raise AssertionError('invalid input accepted')
previous='上一问：Redis键的过期机制是什么？'
standalone='这份Python教程中的列表如何排序？'
false_positive=retrieval_query(standalone,[{'role':'user','text':previous}])
assert false_positive==previous+'\n追问：'+standalone
short='这些'+'字'*46
assert len(short)==48
assert retrieval_query(short,[{'role':'user','text':'旧'*2000}])=='旧'*160+'\n追问：'+short
assert retrieval_query(short+'字',[{'role':'user','text':'旧'*2000}])==short+'字'
assert retrieval_query('新'*2000,[])=='新'*256
report={'status':'passed','frozen_digests':digests,'q12_q13':checks,'invalid_inputs_rejected':len(bad),'boundaries':{'followup_chars':48,'previous_chars':160,'total_chars':256},'known_false_positive':{'question':standalone,'previous':previous,'actual_query':false_positive,'interpretation':'Accepted documented lexical limitation: a short self-contained question containing a demonstrative still borrows an unrelated valid preceding user turn. These tests do not establish semantic disambiguation.'},'scope':'Pure deterministic contract checks; no LLM or embedding inference'}
(out/'behavior-audit-01.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(report,ensure_ascii=False,indent=2))
