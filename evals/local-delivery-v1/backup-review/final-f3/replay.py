"""Independent A-only baseline and original counterexample replays."""
import hashlib
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path
from uuid import uuid4

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review/final-f3')
EXPECTED = {
    'scripts/verify_backup_restore.py': '10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7',
    'scripts/pg_snapshot.py': '35522a14818833006f1019e18b1ff84adb988facd16bfa0c173199bcf7c68fc5',
    'tests/test_backup_restore_tool.py': 'ab5afda8bbf8df519a53fc95051a089753cdf415c674f416332fd47a2c1589d1',
    'tests/test_pg_snapshot.py': 'f14a2fb165638394156b63bfb2d747614fe6a8559369fb8fe27c9ed5d7da42b5',
}
for name, digest in EXPECTED.items():
    assert hashlib.sha256((REPO / name).read_bytes()).hexdigest() == digest
mode, label = sys.argv[1:]
spec = importlib.util.spec_from_file_location('independent_final_a', REPO / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
tool.EVIDENCE = OUT / label
audit = {'mode': mode, 'four_source_sha256': EXPECTED, 'clusters': [], 'environment_checks': [], 'restores': []}
original_start, original_run, original_restore = tool.OwnedCluster.start, tool.run_tool, tool.restore_archive
home = os.environ.get('HOME')
clusters = {}

def check_text(cluster):
    with cluster.connect() as conn:
        return conn.execute("SELECT pg_get_constraintdef(oid,false) FROM pg_constraint WHERE conrelid='vka_chat.responses'::regclass AND conname='chat_stream_bound'").fetchone()[0]

def internal_names(cluster):
    with cluster.connect() as conn:
        return conn.execute("SELECT n.nspname,c.relname,t.tgname,t.tgenabled FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema' AND t.tgisinternal ORDER BY 1,2,3").fetchall()

def start(cluster):
    original_start(cluster)
    clusters[cluster.name] = cluster
    with cluster.connect('postgres') as conn:
        identity = conn.execute('SELECT system_identifier::text FROM pg_control_system()').fetchone()[0]
        settings = dict(conn.execute("SELECT name,setting FROM pg_settings WHERE name IN ('data_directory','unix_socket_directories','listen_addresses','unix_socket_permissions')").fetchall())
    audit['clusters'].append({'name':cluster.name,'system_identifier':identity,'settings':settings,'root_mode':oct(stat.S_IMODE(cluster.root.stat().st_mode)),'socket_mode':oct(stat.S_IMODE(cluster.socket.stat().st_mode))})

def run(binary, args, env, **kwargs):
    assert env.get('HOME') == home
    assert not any(k.upper().startswith('VKA_') for k in env)
    assert 'PGHOST' not in env and 'PGHOSTADDR' not in env
    audit['environment_checks'].append({'binary':binary.name,'home_preserved':True,'work_dir':env['DEV015_WORK_DIR'],'private_passfile':stat.S_IMODE(Path(env['PGPASSFILE']).stat().st_mode)==0o600})
    if binary.name == 'pg_dump' and '--version' not in args:
        audit['source_raw_check'] = check_text(clusters['source'])
        audit['source_internal_trigger_names'] = internal_names(clusters['source'])
    return original_run(binary,args,env,**kwargs)

def restore(cluster, archive, expected_hash, database=tool.DB_NAME):
    try:
        original_restore(cluster,archive,expected_hash,database)
    except BaseException as exc:
        audit['restores'].append({'archive':archive.name,'result':type(exc).__name__,'code':str(exc) if isinstance(exc,tool.VerificationError) else None})
        raise
    audit['restores'].append({'archive':archive.name,'result':'success'})
    before = tool.inventory(cluster)
    audit['restored_raw_check'] = check_text(cluster)
    audit['target_internal_trigger_names'] = internal_names(cluster)
    audit['internal_trigger_names_differ'] = audit['source_internal_trigger_names'] != audit['target_internal_trigger_names']
    audit['internal_trigger_count'] = len(audit['target_internal_trigger_names'])
    assert audit['internal_trigger_names_differ']
    assert len(audit['source_internal_trigger_names']) == audit['internal_trigger_count'] == 128
    audit['restored_sequence_states'] = before['sequences']
    with cluster.connect() as conn:
        audit['restored_operations'] = conn.execute('SELECT state,reserved_microusd,actual_microusd FROM vka_billing.operations ORDER BY state').fetchall()
        if mode == 'internal_trigger':
            from psycopg import errors, sql
            def orphan_insert():
                columns=[r[0] for r in conn.execute("SELECT attname FROM pg_attribute WHERE attrelid='vka_billing.operations'::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum").fetchall()]
                expressions=[sql.Literal(uuid4()) if c in {'operation_id','dispatch_token','response_id'} else sql.Identifier(c) for c in columns]
                conn.execute(sql.SQL("INSERT INTO vka_billing.operations ({}) SELECT {} FROM vka_billing.operations WHERE state='unknown'").format(sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(expressions)))
            audit['internal_triggers_before']=conn.execute("SELECT tgname,tgenabled FROM pg_trigger WHERE tgrelid='vka_billing.operations'::regclass AND tgisinternal ORDER BY tgname").fetchall()
            try:
                with conn.transaction(force_rollback=True):
                    orphan_insert()
            except errors.ForeignKeyViolation:
                audit['orphan_response_operation_rejected_before']=True
            else:
                audit['orphan_response_operation_rejected_before']=False
            conn.execute('ALTER TABLE vka_billing.operations DISABLE TRIGGER ALL')
            audit['internal_triggers_after']=conn.execute("SELECT tgname,tgenabled FROM pg_trigger WHERE tgrelid='vka_billing.operations'::regclass AND tgisinternal ORDER BY tgname").fetchall()
            with conn.transaction(force_rollback=True):
                orphan_insert()
                audit['orphan_response_operation_accepted_after_in_rollback_probe']=conn.execute("SELECT count(*) FROM vka_billing.operations WHERE state='unknown'").fetchone()[0]==2
            assert audit['orphan_response_operation_rejected_before']
            assert audit['orphan_response_operation_accepted_after_in_rollback_probe']
        if mode in {'combined','constraint'}:
            conn.execute('ALTER TABLE vka_billing.operations DROP CONSTRAINT operations_response_id_key')
        if mode in {'combined','index'}:
            conn.execute('DROP INDEX vka_billing.billing_operations_recover')
        if mode in {'combined','default'}:
            conn.execute('ALTER TABLE vka_billing.operations ALTER COLUMN overrun DROP DEFAULT')
        if mode == 'precision':
            audit['jsonb_before'] = conn.execute('SELECT payload::text FROM vka_restore_probe.precision WHERE id=101').fetchone()[0]
            conn.execute("UPDATE vka_restore_probe.precision SET payload=%s::jsonb WHERE id=101", ('{"value":0.10000000000000000002}',))
            audit['jsonb_after'] = conn.execute('SELECT payload::text FROM vka_restore_probe.precision WHERE id=101').fetchone()[0]
            audit['postgres_values_differ'] = conn.execute('SELECT %s::jsonb <> %s::jsonb',(audit['jsonb_before'],audit['jsonb_after'])).fetchone()[0]
        if mode == 'sequence_called':
            conn.execute("SELECT nextval('vka_restore_probe.uncalled')")
        if mode == 'sequence_config':
            conn.execute('ALTER SEQUENCE vka_restore_probe.uncalled INCREMENT BY 5')
        if mode == 'identity_state':
            conn.execute("SELECT setval('vka_restore_probe.precision_id_seq',115,true)")
    if mode == 'combined':
        from psycopg import sql
        with cluster.connect() as conn:
            with conn.transaction(force_rollback=True):
                columns=[r[0] for r in conn.execute("SELECT attname FROM pg_attribute WHERE attrelid='vka_billing.operations'::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum").fetchall()]
                expressions=[sql.Literal(uuid4()) if c in {'operation_id','dispatch_token'} else sql.Identifier(c) for c in columns]
                conn.execute(sql.SQL("INSERT INTO vka_billing.operations ({}) SELECT {} FROM vka_billing.operations WHERE state='unknown'").format(sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(expressions)))
                audit['duplicate_response_operation_accepted_in_rollback_probe']=conn.execute("SELECT count(*) FROM vka_billing.operations WHERE state='unknown'").fetchone()[0]==2
    after=tool.inventory(cluster)
    audit['comparison_after_injection']={'tables_equal':before['tables']==after['tables'],'sequence_states_equal':before['sequences']==after['sequences'],'catalog_equal':before['catalog']==after['catalog'],'inventory_equal':before==after,'changed_catalog_categories':[k for k,v in before['catalog']['objects'].items() if after['catalog']['objects'][k]!=v],'before_sha256':before['sha256'],'after_sha256':after['sha256'],'sequence_states_after':after['sequences']}

tool.OwnedCluster.start=start
tool.run_tool=run
tool.restore_archive=restore
try:
    code=tool.main(['--report',str(OUT/(label+'.json'))])
finally:
    (OUT/(label+'-audit.json')).write_text(json.dumps(audit,indent=2,default=str)+'\n')
raise SystemExit(code)
