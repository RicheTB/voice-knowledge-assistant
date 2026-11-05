import os, sys, json, subprocess, pathlib, socket, time, signal, importlib.util, hashlib, shutil
BASE=pathlib.Path('/private/tmp/vka-dev015-local-review')
REPO=pathlib.Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
PYTHON=str(REPO/'.venv/bin/python'); SCRIPT=str(BASE/'local_mvp.v2.py')
os.umask(0o077)
for k in list(os.environ):
    if k.upper().startswith(('PG','VKA_')): os.environ.pop(k)
os.environ['HOME']=str(BASE); os.environ['TMPDIR']=str(BASE); os.environ['PYTHONDONTWRITEBYTECODE']='1'
ENV={'PATH':'/usr/bin:/bin','HOME':str(BASE),'TMPDIR':str(BASE),'PYTHONDONTWRITEBYTECODE':'1','LC_ALL':'C','LANG':'C'}
spec=importlib.util.spec_from_file_location('local_frozen',SCRIPT); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
def record(name, data):
    (BASE/(name+'.json')).write_text(json.dumps(data,indent=2,default=str)+'\n'); print(name,json.dumps(data,default=str),flush=True)
def cli(name,*args,extra=None,timeout=180):
    cmd=[PYTHON,'-B',SCRIPT,*map(str,args)]
    r=subprocess.run(cmd,env=dict(ENV,**(extra or {})),cwd=BASE,capture_output=True,text=True,timeout=timeout)
    record(name,{'command':cmd,'returncode':r.returncode,'stdout':r.stdout,'stderr':r.stderr}); return r
if __name__=='__main__':
    with socket.socket() as s: s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    args=['init','--root',BASE/'original-v2','--pg-bin','/opt/homebrew/opt/postgresql@17/bin','--redis-bin','/opt/homebrew/bin/redis-server','--web-dist',REPO/'apps/client/dist','--model-root',REPO/'models/bge-m3-5617a9f','--assets',REPO/'evals/bge-m3-cpu-v1/assets.json','--api-port',port]
    r=cli('11-init',*args,extra={'PGHOST':'198.51.100.1','PGSERVICE':'do-not-use','PGOPTIONS':'-c default_transaction_read_only=on','VKA_DATABASE_URL':'postgresql://invalid.invalid/db','VKA_TEXT_API_KEY':'synthetic-never-use','HTTPS_PROXY':'http://127.0.0.1:1','HTTP_PROXY':'http://127.0.0.1:1'})
    if r.returncode: sys.exit(1)
    record('resources',m.resources())
    cli('12-backup','backup','--root',BASE/'original-v2','--output',BASE/'backup')
    cli('13-restore','restore','--backup',BASE/'backup','--root',BASE/'restored')
