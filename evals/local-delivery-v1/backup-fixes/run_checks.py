import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-fixes')
spec = importlib.util.spec_from_file_location('backup_fixes', ROOT / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
tool.EVIDENCE = OUT
mode, label = sys.argv[1:]
original = tool.restore_archive
injected = []
mutations = {
    'constraint': 'ALTER TABLE vka_billing.operations DROP CONSTRAINT operations_response_id_key',
    'index': 'DROP INDEX vka_billing.billing_operations_recover',
    'default': 'ALTER TABLE vka_billing.operations ALTER COLUMN overrun DROP DEFAULT',
    'precision': '''UPDATE vka_restore_probe.precision SET payload='{"value":0.10000000000000000002}' WHERE id=101''',
}
def restore(cluster, archive, expected_hash, database=tool.DB_NAME):
    original(cluster, archive, expected_hash, database)
    if mode != 'base' and archive.name == 'backup.dump' and database == tool.DB_NAME:
        before = tool.inventory(cluster)
        with cluster.connect() as conn:
            conn.execute(mutations[mode])
        after = tool.inventory(cluster)
        injected.append({'mode':mode,'inventory_changed':before != after,
                         'catalog_changed':before['catalog'] != after['catalog'],
                         'tables_changed':before['tables'] != after['tables'],
                         'before_sha256':before['sha256'],'after_sha256':after['sha256']})
        (OUT/(label+'-injection.json')).write_text(json.dumps(injected,indent=2)+'\n')

tool.restore_archive = restore
raise SystemExit(tool.main(['--report',str(OUT/(label+'.json'))]))
