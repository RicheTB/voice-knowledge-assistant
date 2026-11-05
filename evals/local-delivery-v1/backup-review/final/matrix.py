"""Run A-only independent cases serially; preserve each native exit and log."""
import json
import os
import subprocess
import sys
from pathlib import Path

OUT=Path('/private/tmp/vka-dev015-backup-review/final')
cases=['base','combined','constraint','index','default','precision','sequence_called','sequence_config','identity_state']
results=[]
for number,mode in enumerate(cases):
    label='m'+str(number)
    command=[sys.executable,'-I','-B',str(OUT/'replay.py'),mode,label]
    env=dict(os.environ)
    env.update(PGHOST='/private/tmp/dev015-final-unowned',PGHOSTADDR='203.0.113.1',PGPORT='1',PGDATABASE='unowned',PGUSER='unowned',PGSERVICE='unowned',PGSERVICEFILE='/private/tmp/dev015-final-do-not-read',PGPASSFILE='/private/tmp/dev015-final-do-not-read',PGOPTIONS='-c search_path=unsafe',VKA_DATABASE_URL='postgresql://invalid/unowned',VKA_API_TOKEN='synthetic-final',LIBPQ_PATH='/private/tmp/dev015-final-do-not-load')
    with (OUT/(label+'.log')).open('xb') as log:
        process=subprocess.run(command,cwd='/Users/zyb/Desktop/mcp/voice-knowledge-assistant',env=env,stdout=log,stderr=subprocess.STDOUT,timeout=180)
    report=json.loads((OUT/(label+'.json')).read_text())
    expected=0 if mode=='base' else 1
    value={'mode':mode,'command':command,'environment_poison':{k:env[k] for k in ['PGHOST','PGHOSTADDR','PGPORT','PGDATABASE','PGUSER','PGSERVICE','PGSERVICEFILE','PGPASSFILE','PGOPTIONS','VKA_DATABASE_URL','VKA_API_TOKEN','LIBPQ_PATH']},'exit_code':process.returncode,'expected_exit':expected,'status':report['status'],'stage':report['stage'],'error_code':report.get('error_code'),'report':label+'.json','audit':label+'-audit.json'}
    results.append(value)
    (OUT/'matrix-results.json').write_text(json.dumps(results,indent=2)+'\n')
    print(mode,process.returncode,report['status'],report['stage'],flush=True)
    assert process.returncode==expected,value
    assert report['stage']==('complete' if mode=='base' else 'restore_inventory_compare'),value
    if expected:assert report['error_code']=='restored_inventory_mismatch',value
print('All independent A matrix results matched expectations.',flush=True)
