"""Only the requested roundtrip and original F3 full-A negative replay."""
import json
import os
import subprocess
import sys
from pathlib import Path

OUT=Path('/private/tmp/vka-dev015-backup-review/final-f3')
results=[]
for mode,label,expected in [('base','r0',0),('internal_trigger','r1',1)]:
    command=[sys.executable,'-I','-B',str(OUT/'replay.py'),mode,label]
    with (OUT/(label+'.log')).open('xb') as log:
        result=subprocess.run(command,cwd='/Users/zyb/Desktop/mcp/voice-knowledge-assistant',env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT,timeout=180)
    report=json.loads((OUT/(label+'.json')).read_text())
    record={'mode':mode,'command':command,'exit_code':result.returncode,'expected_exit':expected,'status':report['status'],'stage':report['stage'],'error_code':report.get('error_code'),'report':label+'.json','audit':label+'-audit.json'}
    results.append(record)
    (OUT/'pair-results.json').write_text(json.dumps(results,indent=2)+'\n')
    print(json.dumps(record),flush=True)
    assert result.returncode==expected,record
    assert report['stage']==('complete' if expected==0 else 'restore_inventory_compare'),record
    if expected:assert report['error_code']=='restored_inventory_mismatch',record
print('Both targeted native outcomes matched expectations.',flush=True)
