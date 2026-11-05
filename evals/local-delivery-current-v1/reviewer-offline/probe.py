import importlib.util
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys

spec = importlib.util.spec_from_file_location('review_local', 'scripts/local_mvp.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
@contextmanager
def ctx(*a, **kw):
    yield None
class Conn:
    def __enter__(self): return self
    def __exit__(self,*a): pass
base = dict(root='/review/root', output='/review/out', manifest='/review/manifest', confirm_instance_id='instance', confirm_topic_id='topic', acknowledge_stopped_restore=True, topic_id='topic', key='original-key')
def invoke(command, hold, runner):
    args = SimpleNamespace(command=command, **base)
    with patch.multiple(m, locked=ctx, config=lambda r: {'restore_hold':hold,'prerequisites':{}}, artifact_state=lambda c:{}, database=ctx, connect=lambda root:Conn(), verify_migrations=lambda c:None, run_command=runner):
        return m.privacy_operation(args)
calls=[]
def runner(argv, **kw): calls.append((argv,kw)); raise TimeoutError()
try: invoke('replay-deletion',False,runner)
except m.LocalError as e: assert str(e)=='restored_hold_required'
else: raise AssertionError('non-hold accepted')
assert not calls
try: invoke('replay-deletion',True,runner)
except m.LocalError as e: assert str(e)=='privacy_outcome_unknown_check_original_receipt'
else: raise AssertionError('unknown accepted')
assert len(calls)==1
argv,kw=calls[0]; assert argv[1:5]==['-I','-m','vka_core.privacy_cli','--no-env-file']; assert argv[argv.index('--owner-id')+1]=='local'; assert kw['env']==dict(m.clean_env(),VKA_DATABASE_URL=m.dsn(Path('/review/root')))
calls.clear()
def ok(argv,**kw): calls.append((argv,kw)); return b''
result=invoke('deletion-receipt',True,ok)
argv,_=calls[0]; assert argv[5]=='get' and argv[argv.index('--key')+1]=='original-key' and result['restore_hold'] is True
assert set(m.SCHEMAS)=={'vka_billing','vka_chat','vka_privacy','vka_queue','vka_research','vka_source','vka_vector'}
class Rows:
    def __init__(self, rows): self.rows=rows
    def fetchall(self): return self.rows
class DB:
    def __init__(self, schemas): self.schemas=schemas
    def execute(self, query, *a):
        if 'pg_namespace WHERE' in query: return Rows([(x,) for x in self.schemas])
        raise AssertionError('must reject schema set before table scan')
for schemas in (m.SCHEMAS[:-1], tuple(sorted((*m.SCHEMAS,'vka_new')))):
    try: m.inventory(DB(schemas))
    except m.LocalError as e: assert str(e)=='project_schema_mismatch'
    else: raise AssertionError('schema mismatch accepted')
print('PASS: synthetic non-hold, single unknown, fixed environment/owner, original-key get, missing/extra schema')
print('Pure substitutes only; no PostgreSQL or operating-system lifecycle exercised.')
import hashlib, json, os, tempfile
from vka_core import privacy_cli as cli
from vka_core.privacy import PrivacyRepository, canonical_hash
class Cursor:
    def __init__(self, db): self.db=db
    def __enter__(self): return self
    def __exit__(self,*a): pass
    def execute(self,q): self.db.scanned.append(str(q))
    def __iter__(self): return iter([('{"synthetic":true}',)])
class InventoryDB:
    def __init__(self): self.scanned=[]
    def execute(self,q,*a):
        if 'pg_namespace WHERE' in q: return Rows([(x,) for x in m.SCHEMAS])
        if "c.relkind IN" in q: return Rows([('vka_research','policies'),('vka_research','runs'),('vka_privacy','instance'),('vka_privacy','topic_purges')])
        if "c.relkind='S'" in q: return Rows([])
        raise AssertionError(q)
    def cursor(self,**kw): return Cursor(self)
db=InventoryDB()
with patch.object(m,'schema_state',return_value={'synthetic':'catalog'}): result=m.inventory(db)
for table in ('vka_research.policies','vka_research.runs','vka_privacy.instance','vka_privacy.topic_purges'):
    assert result[table]['rows']==1 and result[table]['sha256']==hashlib.sha256(len(b'{"synthetic":true}').to_bytes(8,'big')+b'{"synthetic":true}').hexdigest()
assert len(db.scanned)==4
value={'schema_version':1,'instance_id':'12345678-1234-1234-1234-123456789abc','owner_id':'local','topic_id':'topic','key':'12345678-1234-1234-1234-123456789abd','purged_at':'2026-01-01T00:00:00+00:00'}
manifest={**value,'manifest_sha256':canonical_hash(value)}
repo=PrivacyRepository('postgresql://user@localhost/synthetic')
for owner, instance, topic, ack in [('other',value['instance_id'],'topic',True),('local','wrong','topic',True),('local',value['instance_id'],'wrong',True),('local',value['instance_id'],'topic',False)]:
    try: repo.replay(owner,manifest,instance,topic,ack)
    except ValueError: pass
    else: raise AssertionError('confirmation accepted')
class FakeRepo:
    def __init__(self,dsn): assert dsn=='postgresql://local/synthetic'
    def get_purge(self,owner,topic,key):
        assert (owner,topic,key)==('local','topic','original-key'); return {'ok':True}
root=Path('evals/local-delivery-current-v1/reviewer-offline').resolve()
with tempfile.TemporaryDirectory(dir=root) as d:
    d=Path(d); (d/'.env').write_text('VKA_DATABASE_URL=postgresql://unwanted/escape\n')
    old=os.getcwd(); os.chdir(d)
    try:
        with patch.dict(os.environ,{'VKA_DATABASE_URL':'postgresql://local/synthetic'},clear=True), patch.object(cli,'PrivacyRepository',FakeRepo):
            out=d/'receipt.json'
            assert cli.main(['--no-env-file','get','--owner-id','local','--topic-id','topic','--key','original-key','--output',str(out)])==0
            assert json.loads(out.read_text())=={'ok':True} and (out.stat().st_mode & 0o777)==0o600
            assert cli.main(['--no-env-file','get','--owner-id','local','--topic-id','topic','--key','original-key','--output',str(out)])==2
    finally: os.chdir(old)
print('PASS: synthetic research/privacy row hashes, confirmation mismatches, isolated dotenv and exclusive private receipt')
