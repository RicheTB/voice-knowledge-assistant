import contextlib,json,os,select,shutil,signal,socket,subprocess,sys,tempfile,time
from pathlib import Path
import httpx
repo=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
base=Path(tempfile.mkdtemp(prefix='vka-local-check-',dir='/private/tmp'));base.chmod(0o700)
root, restored, backup=base/'original',base/'restored',base/'backup'
web=base/'web';shutil.copytree('/private/tmp/vka-dev014-browser-dist',web)
assets=base/'assets.json';shutil.copyfile(repo/'evals/bge-m3-cpu-v1/assets.json',assets)
report={'status':'running','root':str(base),'checks':[],'external_calls':0};children=[]
py=str(repo/'.venv/bin/python');tool=str(repo/'scripts/local_mvp.py')
env={**os.environ,'PGHOSTADDR':'198.51.100.4','PGSERVICE':'nonexistent','VKA_DATABASE_URL':'postgresql://invalid/foreign','VKA_TEXT_API_KEY':'synthetic-not-a-real-key','HTTP_PROXY':'http://127.0.0.1:1'}
def step(name):report['stage']=name

def command(*args,expected=0):
 p=subprocess.run([py,'-I',tool,*map(str,args)],cwd=repo,env=env,capture_output=True,text=True,timeout=180)
 report.setdefault('commands',[]).append({'args':list(map(str,args)),'returncode':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
 assert p.returncode==expected,(args,p.returncode,p.stderr)
 return json.loads(p.stdout) if p.stdout else None

@contextlib.contextmanager
def serve(path,review=False):
 p=subprocess.Popen([py,'-I',tool,'run','--root',str(path),*(['--review-only'] if review else [])],cwd=repo,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 children.append(p)
 try:
  limit=time.monotonic()+35
  while time.monotonic()<limit:
   if select.select([p.stdout],[],[],.2)[0]:
    line=p.stdout.readline()
    if not line:raise RuntimeError('stack exited: '+p.stderr.read())
    data=json.loads(line)
    if data.get('status')=='serving':break
   if p.poll() is not None:raise RuntimeError('stack exited')
  else:raise RuntimeError('stack startup timeout')
  token=(path/'api-token').read_text().strip()
  with httpx.Client(base_url=data['url'].replace('/app/',''),headers={'Authorization':'Bearer '+token},trust_env=False,timeout=40) as client:
   yield client
 finally:
  if p.poll() is None:p.send_signal(signal.SIGTERM)
  out,err=p.communicate(timeout=160)
  report.setdefault('shutdowns',[]).append({'returncode':p.returncode,'stdout':out,'stderr':err})
  assert p.returncode==0,err

try:
 step('initialize')
 with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
 command('init','--root',root,'--pg-bin','/opt/homebrew/opt/postgresql@17/bin','--redis-bin','/opt/homebrew/bin/redis-server','--web-dist',web,'--model-root',repo/'models/bge-m3-5617a9f','--assets',assets,'--api-port',port)
 report['checks'].append('owned_init_with_poisoned_parent_environment')
 step('actual_stack_import')
 with serve(root) as c:
  assert c.get('/app/').status_code==200
  assert c.get('/v1/topics',headers={'Authorization':'bad'}).status_code==401
  q=c.post('/v1/topics',json={'topic_id':'restore-topic','name':'合成恢复主题'});assert q.status_code in (200,201),q.text
  raw='<title>本机恢复</title><p>知识资料存储在PostgreSQL中。Redis只缓存检索候选，备份恢复后需要重建缓存。</p>'.encode()
  q=c.post('/v1/topics/restore-topic/source-uploads/backup-note/one',content=raw,headers={'content-type':'text/html'});assert q.status_code in (200,201,202),q.text
  limit=time.monotonic()+60
  while time.monotonic()<limit:
   q=c.get('/v1/topics/restore-topic/collections/by-key/one');assert q.status_code==200,q.text
   if q.json()['job']['phase']=='complete':break
   if q.json()['job']['state'] in ('failed','cancelled'):raise RuntimeError('pipeline failed '+str(q.json()))
   time.sleep(.3)
  else:raise RuntimeError('index timeout')
  q=c.post('/v1/topics/restore-topic/search',json={'query':'资料存储在哪里？','k':1});assert q.status_code==200,q.text
  evidence=q.json();report['first_search']=evidence;assert evidence['evidence'][0]['source_id']=='backup-note'
  command('backup','--root',root,'--output',base/'busy-backup',expected=2)
 report['checks'].extend(['actual_workers_parse_and_bge_index','actual_http_search','busy_backup_rejected','graceful_stop'])
 step('restart')
 with serve(root) as c:assert c.get('/v1/topics').json()['topics'][0]['topic_id']=='restore-topic'
 report['checks'].append('persistent_restart')
 step('backup_restore')
 b=command('backup','--root',root,'--output',backup);report['backup_result']=b
 command('restore','--backup',backup,'--root',restored)
 command('run','--root',restored,expected=2)
 report['checks'].extend(['actual_pg_dump','actual_new_pg_restore','normal_run_refuses_restored_hold'])
 step('review_only_restore')
 with serve(restored,True) as c:
  assert c.get('/v1/topics').json()['topics'][0]['topic_id']=='restore-topic'
  q=c.post('/v1/topics/restore-topic/search',json={'query':'资料存储在哪里？','k':1});assert q.status_code==200,q.text
  report['restored_search']=q.json();assert q.json()['evidence']==evidence['evidence'], 'restored evidence differs'
  disabled=c.post('/v1/topics/restore-topic/source-uploads/new/new',content=b'x',headers={'content-type':'text/plain'});report['disabled_source_status']=disabled.status_code;assert disabled.status_code==409, 'disabled source status '+str(disabled.status_code)
  for path,body in [('/v1/topics',{'topic_id':'cannot-write','name':'blocked'}),('/v1/memories',{'topic_id':None,'key':'probe','value':'blocked','expected_version':0}),('/v1/topics/restore-topic/imports',{})]:
   assert c.post(path,json=body).status_code==409
 report['checks'].extend(['restored_http_reads_and_real_bge_search','source_dispatch_disabled_in_review_only','review_business_mutations_blocked'])
 step('artifact_and_private_directory_drift')
 original_assets=assets.read_bytes();assets.write_bytes(original_assets+b' ')
 command('restore','--backup',backup,'--root',base/'drift-model',expected=2)
 assert not (base/'drift-model').exists();assets.write_bytes(original_assets)
 original_html=(web/'index.html').read_bytes();(web/'index.html').write_bytes(original_html+b' ')
 command('restore','--backup',backup,'--root',base/'drift-web',expected=2)
 assert not (base/'drift-web').exists();(web/'index.html').write_bytes(original_html)
 original_config=(root/'pgdata/postgresql.conf').read_bytes()
 (root/'pgdata/postgresql.conf').write_bytes(original_config+b'\n# unexpected configuration drift\n')
 command('backup','--root',root,'--output',base/'drift-pg',expected=2)
 assert not (root/'pgdata/postmaster.pid').exists()
 (root/'pgdata/postgresql.conf').write_bytes(original_config)
 for dirname in ('runs','redis'):
  existing=root/dirname; kept=root/(dirname+'-kept');outside=base/('outside-'+dirname);outside.mkdir(mode=0o700)
  existing.rename(kept);existing.symlink_to(outside,target_is_directory=True)
  command('run','--root',root,expected=2)
  assert list(outside.iterdir())==[] and not (root/'pgdata/postmaster.pid').exists()
  existing.unlink();kept.rename(existing)
 report['checks'].extend(['model_manifest_drift_refused','web_build_drift_refused','pg_config_drift_refused_before_start','private_runs_and_redis_aliases_refused'])
 step('tamper_and_target_refusals')
 command('restore','--backup',backup,'--root',restored,expected=2)
 with (backup/'database.dump').open('ab') as f:f.write(b'tamper')
 command('restore','--backup',backup,'--root',base/'bad-restore',expected=2)
 assert not (base/'bad-restore').exists()
 report['checks'].extend(['nonempty_restore_target_refused','tampered_dump_rejected_before_new_root'])
 report['status']='passed'
except Exception as exc:
 report['status']='failed';report['diagnostic']=str(exc)
finally:
 for p in children:
  if p.poll() is None:p.terminate();p.wait(timeout=160)
 report['retained_private_fixture']=str(base)
 Path('/private/tmp/vka-dev015-main/stack-seventh.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
 print(json.dumps({'status':report['status'],'stage':report.get('stage'),'root':str(base)}))
 sys.exit(0 if report['status']=='passed' else 1)
