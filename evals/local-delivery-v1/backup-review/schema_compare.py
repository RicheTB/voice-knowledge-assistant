"""Independent catalog comparison beyond the tool's columns-only inventory."""
import importlib.util
import json
from pathlib import Path

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review')
spec = importlib.util.spec_from_file_location('reviewed_backup', REPO / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
tool.EVIDENCE = OUT / 's1'
queries = {
    'schemas': "SELECT nspname FROM pg_namespace WHERE nspname LIKE 'vka_%' OR nspname='public' ORDER BY 1",
    'relations': "SELECT n.nspname,c.relname,c.relkind,c.relpersistence,c.relrowsecurity,c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname LIKE 'vka_%' OR n.nspname='public' ORDER BY 1,2",
    'columns': "SELECT n.nspname,c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attidentity,a.attgenerated,pg_get_expr(d.adbin,d.adrelid) FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum WHERE (n.nspname LIKE 'vka_%' OR n.nspname='public') AND a.attnum>0 AND NOT a.attisdropped ORDER BY 1,2,3",
    'constraints': "SELECT n.nspname,c.relname,k.conname,k.contype,k.convalidated,k.condeferrable,k.condeferred,pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_namespace n ON n.oid=k.connamespace LEFT JOIN pg_class c ON c.oid=k.conrelid WHERE n.nspname LIKE 'vka_%' OR n.nspname='public' ORDER BY 1,2,3",
    'indexes': "SELECT schemaname,tablename,indexname,indexdef FROM pg_indexes WHERE schemaname LIKE 'vka_%' OR schemaname='public' ORDER BY 1,2,3",
    'functions': "SELECT n.nspname,p.proname,pg_get_function_identity_arguments(p.oid),pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE (n.nspname LIKE 'vka_%' OR n.nspname='public') AND p.prokind IN ('f','p') ORDER BY 1,2,3",
    'triggers': "SELECT n.nspname,c.relname,t.tgname,pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE (n.nspname LIKE 'vka_%' OR n.nspname='public') AND NOT t.tgisinternal ORDER BY 1,2,3",
    'extensions': "SELECT e.extname,e.extversion,n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace ORDER BY 1",
}
audit = {'script_sha256': tool.digest_file(REPO / 'scripts/verify_backup_restore.py'), 'comparison': 'catalog metadata without owners, ACLs, OIDs, database locale or cluster roles', 'queries': queries}

def catalog(cluster):
    with cluster.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return {name: conn.execute(query).fetchall() for name, query in queries.items()}

original_run = tool.run_tool
original_restore = tool.restore_archive

def run(binary, args, env, **kwargs):
    if binary.name == 'pg_dump' and '--version' not in args:
        class Source:
            def connect(self):
                import psycopg
                return psycopg.connect(args[args.index('--dbname') + 1])
        audit['source'] = catalog(Source())
    return original_run(binary, args, env, **kwargs)

def restore(cluster, archive, expected_hash, database=tool.DB_NAME):
    original_restore(cluster, archive, expected_hash, database)
    if archive.name == 'backup.dump' and database == tool.DB_NAME:
        audit['target'] = catalog(cluster)
        audit['equal'] = audit['source'] == audit['target']
        audit['counts'] = {key: len(value) for key, value in audit['source'].items()}
        (OUT / 'schema-catalog.json').write_text(json.dumps(audit, indent=2) + '\n')
        assert audit['equal'], 'independent schema catalog mismatch'

tool.run_tool = run
tool.restore_archive = restore
code = tool.main(['--report', str(OUT / 'schema-baseline.json')])
raise SystemExit(code)
