"""Actual PG counterexample to inventory()'s general JSONB completeness claim."""
import importlib.util
import json
import os
import tempfile
from pathlib import Path

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review')
spec = importlib.util.spec_from_file_location('reviewed_backup', REPO / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
root = Path(tempfile.mkdtemp(prefix='h-',dir=OUT))
config = root / 'config'
config.mkdir(mode=0o700)
for name in ['pass','service']:
    (config/name).touch(mode=0o600)
env = tool.clean_environment(dict(os.environ))
env.update(DEV015_WORK_DIR=str(config),PGPASSFILE=str(config/'pass'),PGSERVICEFILE=str(config/'service'),PGSYSCONFDIR=str(config))
cluster = tool.OwnedCluster(root,'source',env)
result = {'scope': 'legal arbitrary JSONB in a new synthetic table; not an assertion that the frozen 88-row fixture contains fractional JSON numbers','script_sha256':tool.digest_file(REPO/'scripts/verify_backup_restore.py')}
previous = dict(os.environ)
try:
    os.environ.clear(); os.environ.update(env)
    cluster.start(); cluster.create_database()
    with cluster.connect() as conn:
        conn.execute('CREATE TABLE public.hash_precision (doc jsonb NOT NULL)')
        conn.execute('INSERT INTO public.hash_precision VALUES (%s::jsonb)', ('{"value":0.10000000000000000001}',))
        result['source_jsonb_text'] = conn.execute('SELECT doc::text FROM public.hash_precision').fetchone()[0]
    first = tool.inventory(cluster)
    with cluster.connect() as conn:
        conn.execute('UPDATE public.hash_precision SET doc=%s::jsonb', ('{"value":0.10000000000000000002}',))
        result['changed_jsonb_text'] = conn.execute('SELECT doc::text FROM public.hash_precision').fetchone()[0]
        result['postgres_considers_values_different'] = conn.execute('SELECT %s::jsonb <> %s::jsonb', (result['source_jsonb_text'],result['changed_jsonb_text'])).fetchone()[0]
    second = tool.inventory(cluster)
    result.update(first_inventory=first,second_inventory=second,inventory_equal_despite_real_change=first==second)
    assert result['postgres_considers_values_different'] and first==second
finally:
    result['cleanup'] = cluster.cleanup()
    import shutil
    shutil.rmtree(config)
    os.environ.clear(); os.environ.update(previous)
    (OUT/'hash-precision.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
