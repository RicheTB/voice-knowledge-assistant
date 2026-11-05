from probe_v2 import *
root=BASE/'original-v2'; c=m.config(root)
# Preserve source digest before and after all failed restore attempts.
with m.locked(root),m.database(c):
    with m.connect(root) as conn: original_before=m.inventory(conn)
source=BASE/'seed-backup'

def variant(name, edit):
    p=BASE/name; shutil.copytree(source,p); edit(p); return p

def editmeta(p, fn):
    f=p/'manifest.json'; meta=json.loads(f.read_text()); fn(meta); f.write_text(json.dumps(meta))

tests=[
('40-corrupt-dump',lambda p:(p/'database.dump').write_bytes((p/'database.dump').read_bytes()+b'corruption')),
('41-resources',lambda p:editmeta(p,lambda meta:meta['resources'].update({'vka_core/probe.py':'0'*64}))),
('42-inventory',lambda p:editmeta(p,lambda meta:meta['inventory']['vka_billing.operations'].update({'rows':999}))),
('43-json-duplicate',lambda p:(p/'manifest.json').write_text('{"format":1,"format":1}')),
('44-dump-symlink',lambda p:((p/'database.dump').unlink(),(p/'database.dump').symlink_to(source/'database.dump'))),
]
for name,edit in tests:
    src=variant(name,edit); target=BASE/(name+'-dst')
    cli(name,'restore','--backup',src,'--root',target)
    record(name+'-state',{'target_exists':target.exists(),'postmaster_pid':(target/'pgdata/postmaster.pid').exists(),'ready':json.loads((target/'local.json').read_text())['ready'] if (target/'local.json').exists() else None})
# Existing empty and nonempty targets both refused, sentinel unchanged.
for name,nonempty in [('45-nonempty',True),('46-empty',False)]:
    target=BASE/name; target.mkdir(mode=0o700)
    if nonempty: (target/'sentinel').write_text('do not overwrite')
    cli(name,'restore','--backup',source,'--root',target)
    record(name+'-state',{'files':[p.name for p in target.iterdir()],'sentinel':(target/'sentinel').read_text() if nonempty else None})
# Private root/config permissions and root symlink.
held=BASE/'restored'
held.chmod(0o755)
try: cli('47-permission','backup','--root',held,'--output',BASE/'bad-mode-backup')
finally: held.chmod(0o700)
alias=BASE/'root-alias'; alias.symlink_to(held,target_is_directory=True)
cli('48-root-symlink','backup','--root',alias,'--output',BASE/'alias-backup')
with m.locked(root),m.database(c):
    with m.connect(root) as conn: original_after=m.inventory(conn)
record('49-source-intact',{'inventory_equal':original_before==original_after,'source_dump_sha':m.sha_file(source/'database.dump')})
# A redirected runtime subdirectory is not rejected.
held_c=m.config(held)
for directory in ['runs','redis']:
    actual=BASE/('outside-'+directory); actual.mkdir(mode=0o700)
    (held/directory).rename(held/(directory+'-original'))
    (held/directory).symlink_to(actual,target_is_directory=True)
cmd=[PYTHON,'-B',SCRIPT,'run','--root',str(held),'--review-only']
log=open(BASE/'50-symlink-runtime.log','w'); p=subprocess.Popen(cmd,env=ENV,cwd=BASE,stdout=log,stderr=log)
try:
    deadline=time.monotonic()+45
    while p.poll() is None and time.monotonic()<deadline and '"status": "serving"' not in (BASE/'50-symlink-runtime.log').read_text(): time.sleep(.05)
    record('50-symlink-runtime',{'command':cmd,'log':(BASE/'50-symlink-runtime.log').read_text(),'outside_redis_socket':(BASE/'outside-redis/cache.sock').is_socket(),'outside_runs_children':[x.name for x in (BASE/'outside-runs').iterdir()]})
finally:
    if p.poll() is None: p.terminate()
    p.wait(40); log.close()
    for directory in ['runs','redis']:
        (held/directory).unlink(); (held/(directory+'-original')).rename(held/directory)
# Asset/build drift accepted against an unchanged valid backup manifest.
asset=BASE/'bound-assets.json'; shutil.copyfile(REPO/'evals/bge-m3-cpu-v1/assets.json',asset)
dist=BASE/'bound-dist'; shutil.copytree(REPO/'apps/client/dist',dist)
hc=m.config(held); hc['assets']=str(asset); hc['web_dist']=str(dist); m.update_config(held,hc)
cli('51-asset-backup','backup','--root',held,'--output',BASE/'asset-backup')
old={'assets':hashlib.sha256(asset.read_bytes()).hexdigest(),'index':hashlib.sha256((dist/'index.html').read_bytes()).hexdigest()}
manifest=json.loads(asset.read_text()); manifest['revision']='f'*40; asset.write_text(json.dumps(manifest))
(dist/'index.html').write_text('<!doctype html><title>changed after backup</title>')
new={'assets':hashlib.sha256(asset.read_bytes()).hexdigest(),'index':hashlib.sha256((dist/'index.html').read_bytes()).hexdigest()}
cli('52-asset-drift-restore','restore','--backup',BASE/'asset-backup','--root',BASE/'asset-dst')
record('52-asset-drift',{'before':old,'after':new,'backup_manifest_unchanged':True,'declared_original_revision':json.loads((REPO/'evals/bge-m3-cpu-v1/assets.json').read_text())['revision'],'current_revision':manifest['revision']})
