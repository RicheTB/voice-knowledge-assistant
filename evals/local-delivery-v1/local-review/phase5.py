from probe_v2 import *
import httpx, base64
SCRIPT=str(BASE/'local_mvp.v3.py')
spec=importlib.util.spec_from_file_location('local_v3',SCRIPT); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
# cli from probe_v2 retains its module globals; invoke explicit argv here.
def execute(name,*args):
    cmd=[PYTHON,'-B',SCRIPT,*map(str,args)]; r=subprocess.run(cmd,env=ENV,cwd=BASE,capture_output=True,text=True,timeout=180)
    record(name,{'command':cmd,'returncode':r.returncode,'stdout':r.stdout,'stderr':r.stderr}); return r
root=BASE/'original-v2'; c=m.config(root)
for n,sig,at in [('70-int-start',signal.SIGINT,'start'),('71-term-start',signal.SIGTERM,'start'),('72-term-dump',signal.SIGTERM,'dump'),('73-int-dump',signal.SIGINT,'dump')]:
    target=BASE/n; cmd=[PYTHON,'-B',SCRIPT,'backup','--root',str(root),'--output',str(target)]
    p=subprocess.Popen(cmd,env=ENV,cwd=BASE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    watch=root/'pgdata/postmaster.pid' if at=='start' else target/'database.dump'
    deadline=time.monotonic()+20
    while p.poll() is None and time.monotonic()<deadline and not watch.exists(): time.sleep(.0005)
    seen=watch.exists()
    if seen: p.send_signal(sig)
    out,err=p.communicate(timeout=40); time.sleep(.3)
    pidfile=root/'pgdata/postmaster.pid'; leaked=None
    if pidfile.exists():
        pid=int(pidfile.read_text().splitlines()[0]); leaked={'pid':pid}
        try: os.kill(pid,0); leaked['alive']=True
        except ProcessLookupError: leaked['alive']=False
    record(n,{'command':cmd,'signal':sig.name,'at':at,'window_observed':seen,'returncode':p.returncode,'stdout':out,'stderr':err,'leaked_postmaster':leaked})
    if leaked: m.pg(c,'-m','fast','-w','stop')
held=BASE/'held'; hc=m.config(held)
with m.locked(held),m.database(hc):
    with m.connect(held) as conn: before=m.inventory(conn)
cmd=[PYTHON,'-B',SCRIPT,'run','--root',str(held),'--review-only']
log=open(BASE/'74-review-v3.log','w'); p=subprocess.Popen(cmd,env=ENV,cwd=BASE,stdout=log,stderr=log)
try:
    deadline=time.monotonic()+50
    while p.poll() is None and time.monotonic()<deadline and '"status": "serving"' not in (BASE/'74-review-v3.log').read_text(): time.sleep(.05)
    if p.poll() is not None: raise RuntimeError((BASE/'74-review-v3.log').read_text())
    env,token=m.settings_env(held,hc,True)
    with httpx.Client(base_url=f"http://127.0.0.1:{hc['api_port']}",headers={'Authorization':'Bearer '+token},trust_env=False,timeout=10) as client:
        cases=[('topic','/v1/topics',{'topic_id':'written-v3','name':'write should fail'}),('memory','/v1/memories',{'topic_id':None,'key':'probe','value':'mutated-in-review','expected_version':2}),('import','/v1/topics/audit/imports',{'key':'review-import-v3','documents':[{'source_id':'review-source','filename':'a.txt','content_base64':base64.b64encode(b'synthetic review data').decode()}]}),('search','/v1/topics/audit/search',{}),('resolve','/v1/topics/audit/evidence/resolve',{}),('encoded-import','/v1/topics/audit/%69mports',{}),('encoded-search','/v1/topics/audit/%73earch',{})]
        results={}
        for name,path,body in cases:
            r=client.post(path,json=body); results[name]={'path':path,'body':body,'status':r.status_code,'response':r.json()}
        r=client.get('/v1/topics'); results['get']={'status':r.status_code}
        record('74-review-v3',{'command':cmd,'responses':results})
    with m.connect(held) as conn: after=m.inventory(conn)
    record('75-review-v3-inventory',{'inventory_equal':before==after,'changed_tables':[k for k in before if before[k]!=after[k]],'text_key_absent':'VKA_TEXT_API_KEY' not in env})
finally:
    if p.poll() is None:p.terminate()
    p.wait(40); log.close()
record('76-v3-cleanup',{'pidfile_present':(held/'pgdata/postmaster.pid').exists(),'redis_socket_present':(held/'redis/cache.sock').exists()})
