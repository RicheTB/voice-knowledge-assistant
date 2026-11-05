import importlib.util
import json
from pathlib import Path
import psycopg

ROOT=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT=Path('/private/tmp/vka-dev015-backup-fixes')
spec=importlib.util.spec_from_file_location('normalization_tool',ROOT/'scripts/verify_backup_restore.py')
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
tool.EVIDENCE=OUT
run=tool.run_tool
restore=tool.restore_archive
audit={}
query="SELECT pg_get_constraintdef(oid,false) FROM pg_constraint WHERE conrelid='vka_chat.responses'::regclass AND conname='chat_stream_bound'"
def observe(conn):
 conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
 return {'raw_check':conn.execute(query).fetchone()[0],
         'catalog':tool.load_snapshot_helper().snapshot_catalog(conn)}
def run_tool(binary,args,env,**kwargs):
 if binary.name=='pg_dump' and '--version' not in args:
  with psycopg.connect(args[args.index('--dbname')+1]) as conn:
   audit['source']=observe(conn)
 return run(binary,args,env,**kwargs)
def restore_archive(cluster,archive,expected_hash,database=tool.DB_NAME):
 restore(cluster,archive,expected_hash,database)
 if archive.name=='backup.dump' and database==tool.DB_NAME:
  with cluster.connect() as conn:
   audit['restored']=observe(conn)
  audit['raw_checks_differ']=audit['source']['raw_check']!=audit['restored']['raw_check']
  audit['normalized_catalog_equal']=audit['source']['catalog']==audit['restored']['catalog']
  (OUT/'check-normalization.json').write_text(json.dumps(audit,indent=2)+'\n')
  assert audit['raw_checks_differ'] and audit['normalized_catalog_equal']
tool.run_tool=run_tool;tool.restore_archive=restore_archive
raise SystemExit(tool.main(['--report',str(OUT/'base-normalization.json')]))
