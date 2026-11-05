"""F3 probe: real owned roundtrip, optionally disabling the restored RI triggers."""
import importlib.util
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from psycopg import errors, sql

ROOT = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-f3')
mode, label = sys.argv[1:]
assert mode in {'base', 'disabled'}
spec = importlib.util.spec_from_file_location('f3_backup', ROOT / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
tool.EVIDENCE = OUT
original_start, original_run, original_restore = tool.OwnedCluster.start, tool.run_tool, tool.restore_archive
clusters = {}
audit = {'mode': mode, 'script_sha256': tool.digest_file(ROOT/'scripts/verify_backup_restore.py'),
         'helper_sha256': tool.digest_file(ROOT/'scripts/pg_snapshot.py')}
parent_home = os.environ.get('HOME')
source_inventory = None

def observe(cluster):
    with cluster.connect() as conn:
        triggers = conn.execute(
            "SELECT t.tgname,t.tgenabled,t.tgdeferrable,t.tginitdeferred,k.conname,"
            "t.tgfoid::regprocedure::text,t.tgtype FROM pg_trigger t "
            "LEFT JOIN pg_constraint k ON k.oid=t.tgconstraint "
            "WHERE t.tgrelid='vka_billing.operations'::regclass AND t.tgisinternal "
            "ORDER BY t.tgname").fetchall()
        check = conn.execute("SELECT pg_get_constraintdef(oid,false) FROM pg_constraint "
                             "WHERE conrelid='vka_chat.responses'::regclass "
                             "AND conname='chat_stream_bound'").fetchone()[0]
        return {'raw_operation_triggers':triggers,'raw_check':check}

def start(cluster):
    original_start(cluster)
    clusters[cluster.name] = cluster

def run(binary, args, env, **kwargs):
    global source_inventory
    assert env.get('HOME') == parent_home
    if binary.name == 'pg_dump' and '--version' not in args:
        source_inventory = tool.inventory(clusters['source'])
        audit['source'] = observe(clusters['source'])
    return original_run(binary, args, env, **kwargs)

def restore(cluster, archive, expected_hash, database=tool.DB_NAME):
    original_restore(cluster, archive, expected_hash, database)
    if archive.name != 'backup.dump' or database != tool.DB_NAME:
        return
    before = tool.inventory(cluster)
    audit['restored'] = observe(cluster)
    audit['roundtrip'] = {
        'all_inventory_equal': source_inventory == before,
        'catalog_equal': source_inventory['catalog'] == before['catalog'],
        'internal_triggers': before['catalog']['objects']['internal_triggers'],
        'sequences': before['sequences'],
        'raw_check_different': audit['source']['raw_check'] != audit['restored']['raw_check'],
        'raw_ri_names_different': [t[0] for t in audit['source']['raw_operation_triggers']] !=
                                  [t[0] for t in audit['restored']['raw_operation_triggers']],
    }
    assert audit['roundtrip']['all_inventory_equal'] and audit['roundtrip']['raw_check_different']
    if mode == 'disabled':
        with cluster.connect() as conn:
            columns = [r[0] for r in conn.execute(
                "SELECT attname FROM pg_attribute WHERE attrelid='vka_billing.operations'::regclass "
                "AND attnum>0 AND NOT attisdropped ORDER BY attnum").fetchall()]
            def orphan_insert():
                expr = [sql.Literal(uuid4()) if c in {'operation_id','dispatch_token','response_id'}
                        else sql.Identifier(c) for c in columns]
                conn.execute(sql.SQL("INSERT INTO vka_billing.operations ({}) SELECT {} "
                                     "FROM vka_billing.operations WHERE state='unknown'").format(
                    sql.SQL(',').join(map(sql.Identifier,columns)), sql.SQL(',').join(expr)))
            try:
                with conn.transaction(force_rollback=True):
                    orphan_insert()
            except errors.ForeignKeyViolation:
                audit['orphan_rejected_before'] = True
            else:
                raise AssertionError('orphan unexpectedly accepted before fault injection')
            conn.execute('ALTER TABLE vka_billing.operations DISABLE TRIGGER ALL')
            audit['disabled_count'] = conn.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgrelid='vka_billing.operations'::regclass "
                "AND tgisinternal AND tgenabled='D'").fetchone()[0]
            assert audit['disabled_count'] == 8
            with conn.transaction(force_rollback=True):
                orphan_insert()
                audit['orphan_accepted_after_in_rollback'] = conn.execute(
                    "SELECT count(*) FROM vka_billing.operations WHERE state='unknown'").fetchone()[0] == 2
                assert audit['orphan_accepted_after_in_rollback']
        after = tool.inventory(cluster)
        audit['injection'] = {'tables_equal':before['tables'] == after['tables'],
                              'sequences_equal':before['sequences'] == after['sequences'],
                              'catalog_equal':before['catalog'] == after['catalog'],
                              'changed_categories':[k for k in before['catalog']['objects']
                                  if before['catalog']['objects'][k] != after['catalog']['objects'][k]],
                              'internal_before':before['catalog']['objects']['internal_triggers'],
                              'internal_after':after['catalog']['objects']['internal_triggers']}
        assert audit['injection']['tables_equal'] and audit['injection']['sequences_equal']
        assert audit['injection']['changed_categories'] == ['internal_triggers']
        audit['after_injection'] = observe(cluster)

tool.OwnedCluster.start, tool.run_tool, tool.restore_archive = start, run, restore
try:
    code = tool.main(['--report',str(OUT/(label+'.json'))])
finally:
    with (OUT/(label+'-audit.json')).open('x') as stream:
        json.dump(audit,stream,indent=2);stream.write('\n')
raise SystemExit(code)
