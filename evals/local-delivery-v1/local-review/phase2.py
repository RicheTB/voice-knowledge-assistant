from probe_v2 import *
import httpx, base64
from uuid import uuid4
from datetime import datetime, timedelta, timezone
root=BASE/'original-v2'; c=m.config(root)

def children(pid):
    rows=subprocess.check_output(['/bin/ps','-axo','pid=,ppid='],text=True)
    pairs=[tuple(map(int,r.split())) for r in rows.splitlines()]
    return [p for p,pp in pairs if pp==pid]
def alive(pid):
    try: os.kill(pid,0); return True
    except ProcessLookupError: return False
def start_run(name,rt,review=False):
    cmd=[PYTHON,'-B',SCRIPT,'run','--root',str(rt)]+(['--review-only'] if review else [])
    log=open(BASE/(name+'.log'),'w'); p=subprocess.Popen(cmd,env=ENV,cwd=BASE,stdout=log,stderr=log)
    deadline=time.monotonic()+50
    while time.monotonic()<deadline:
        data=(BASE/(name+'.log')).read_text()
        if '"status": "serving"' in data: return p,log,cmd
        if p.poll() is not None: raise RuntimeError(data)
        time.sleep(.05)
    p.terminate(); p.wait(30); raise TimeoutError(name)
def stop_run(p,log,name,cmd,extra=None,send=True):
    ids=children(p.pid)
    if send: p.send_signal(signal.SIGTERM)
    out=p.wait(40); log.close(); time.sleep(.1)
    record(name,{'command':cmd,'returncode':out,'log':(BASE/(name+'.log')).read_text(),'child_pids':ids,'survivors':[pid for pid in ids if alive(pid)],**(extra or {})})

# Actual foreground stack and failure of an owned worker (empty queue: no inference).
p,log,cmd=start_run('20-normal',root)
try:
    ids=children(p.pid)
    processes={pid:subprocess.check_output(['/bin/ps','-p',str(pid),'-o','command='],text=True).strip() for pid in ids}
    record('20-owned-children',processes)
    cli('21-busy-backup','backup','--root',root,'--output',BASE/'busy-backup')
    worker=next(pid for pid,text in processes.items() if 'vka_worker.main --imports' in text)
    os.kill(worker,signal.SIGTERM)
    stop_run(p,log,'20-normal',cmd,{'pg_stopped':None},send=False)
finally:
    if p.poll() is None: p.terminate(); p.wait(40)
record('22-cleanup',{'postmaster_pid_present':(root/'pgdata/postmaster.pid').exists(),'redis_socket_present':(root/'redis/cache.sock').exists()})

# Seed synthetic ledger state through actual repositories; no runtime/model calls.
from vka_core.workspace import WorkspaceRepository
from vka_core.chat_store import ChatRepository
from vka_core.billing import BillingRepository
with m.locked(root),m.database(c):
    ds=m.dsn(root); WorkspaceRepository(ds).create_topic('local','audit','独立复核')
    ch=ChatRepository(ds); b=BillingRepository(ds)
    ch.put_memory('local',None,'probe','original-memory',0)
    spec={'provider':'deepseek','model_id':'deepseek-flash','endpoint':'https://api.deepseek.com','price_version':'probe-v1','input_price_microusd_per_million':1000000,'output_price_microusd_per_million':2000000,'monthly_limit_microusd':1000,'topic_limit_microusd':1000,'call_limit_microusd':1000,'input_token_limit':1000,'output_token_limit':100,'allowed_data':['question'],'expires_at':(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()}
    b.put_policy('local','audit',spec,0,0)
    cid=str(uuid4()); ch.create_conversation('local','audit',cid,'audit')
    begun=ch.begin('local','audit',cid,'audit-question','synthetic question',str(uuid4())); ctx=ch.context('local','audit',cid)
    admission=b.admit('local','audit',begun['response']['response_id'],begun['token'],ctx['snapshot'],ctx['revision'],1,'deepseek-flash','f'*64,['question'],10,5)
    b.mark_unknown('local',admission['operation']['operation_id'],admission['dispatch_token'])
    with m.connect(root) as conn: before=m.inventory(conn)
    record('23-seed',{'operation_id':admission['operation']['operation_id'],'summary':b.summary('local','audit'),'inventory':before})
cli('24-seeded-backup','backup','--root',root,'--output',BASE/'seed-backup')
cli('25-seeded-restore','restore','--backup',BASE/'seed-backup','--root',BASE/'held')
held=BASE/'held'; hc=m.config(held)
with m.locked(held),m.database(hc):
    with m.connect(held) as conn: after=m.inventory(conn)
    record('26-restored-equality',{'inventory_equal':before==after,'summary':BillingRepository(m.dsn(held)).summary('local','audit')})
cli('27-hold-normal-run','run','--root',held)
p,log,cmd=start_run('28-review',held,True)
try:
    ids=children(p.pid); proc={pid:subprocess.check_output(['/bin/ps','-p',str(pid),'-o','command='],text=True).strip() for pid in ids}
    env,token=m.settings_env(held,hc,True)
    record('28-review-processes',{'processes':proc,'sources_enabled':env['VKA_API_SOURCES_ENABLED'],'text_key_absent':'VKA_TEXT_API_KEY' not in env})
    with httpx.Client(base_url=f"http://127.0.0.1:{hc['api_port']}",headers={'Authorization':'Bearer '+token},trust_env=False,timeout=10) as client:
        cases=[('topic','/v1/topics',{'topic_id':'written-in-review','name':'write succeeds'}),('memory','/v1/memories',{'topic_id':None,'key':'probe','value':'mutated-in-review','expected_version':1}),('import','/v1/topics/audit/imports',{'key':'review-import','documents':[{'source_id':'review-source','filename':'a.txt','content_base64':base64.b64encode(b'synthetic review data').decode()}]})]
        results={}
        for name,path,body in cases:
            r=client.post(path,json=body); results[name]={'path':path,'request':body,'status':r.status_code,'response':r.json()}
        # Explicit reconcile exists by design; report separately, do not call it.
        record('29-review-writes',results)
    with m.connect(held) as conn:
        review_inv=m.inventory(conn)
        record('29-review-db-delta',{'changed_tables':[k for k in after if after[k]!=review_inv[k]],'unknown_rows':conn.execute("SELECT state,reserved_microusd,actual_microusd FROM vka_billing.operations").fetchall()})
finally:
    stop_run(p,log,'28-review',cmd)
# Natural SIGINT while pg_ctl starts during backup (no monkeypatch).
cmd=[PYTHON,'-B',SCRIPT,'backup','--root',str(root),'--output',str(BASE/'interrupted-backup')]
p=subprocess.Popen(cmd,env=ENV,cwd=BASE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
deadline=time.monotonic()+20
while time.monotonic()<deadline and p.poll() is None and not (root/'pgdata/postmaster.pid').exists(): time.sleep(.0005)
seen=(root/'pgdata/postmaster.pid').exists()
if seen: p.send_signal(signal.SIGINT)
out,err=p.communicate(timeout=40); time.sleep(.3)
pidfile=root/'pgdata/postmaster.pid'; leaked=None
if pidfile.exists():
    pid=int(pidfile.read_text().splitlines()[0]); leaked={'pid':pid,'alive':alive(pid)}
record('30-interrupt-backup',{'command':cmd,'observed_pid_before_SIGINT':seen,'returncode':p.returncode,'stdout':out,'stderr':err,'leaked_postmaster':leaked})
if leaked:
    # Only our known self-created cluster, explicit cleanup by reviewer.
    m.pg(c,'-m','fast','-w','stop')
record('31-interrupt-reviewer-cleanup',{'pidfile_present':pidfile.exists()})
