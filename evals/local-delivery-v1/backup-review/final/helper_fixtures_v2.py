"""Fresh reviewer fixtures for original F2 and CHECK equivalence/OR semantics."""
import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
from pathlib import Path

from psycopg import errors, sql

REPO=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT=Path('/private/tmp/vka-dev015-backup-review/final')
EXPECTED={'scripts/verify_backup_restore.py':'10dbd7cf681e110bc0658fdd77a414bda15a1284af4ddbfc1cf61f48f4f30cc7','scripts/pg_snapshot.py':'7744e6b6f12186315e8135a61dbf29cf7d20ae6e27cf36b7813ffb6c0802ec49'}
for path,digest in EXPECTED.items():assert hashlib.sha256((REPO/path).read_bytes()).hexdigest()==digest
spec=importlib.util.spec_from_file_location('final_independent_fixture',REPO/'scripts/verify_backup_restore.py')
tool=importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)
helper=tool.load_snapshot_helper()
root=Path(tempfile.mkdtemp(prefix='hf-',dir=OUT))
config=root/'config'; config.mkdir(mode=0o700)
for name in ['pass','service']:(config/name).touch(mode=0o600)
previous=dict(os.environ)
env=tool.clean_environment(previous)
env.update(DEV015_WORK_DIR=str(config),PGPASSFILE=str(config/'pass'),PGSERVICEFILE=str(config/'service'),PGSYSCONFDIR=str(config))
cluster=tool.OwnedCluster(root,'source',env)
evidence={'source_sha256':EXPECTED,'home_preserved':env.get('HOME')==previous.get('HOME'),'schema_fixture_sql':[], 'outcome':'not_completed'}

def check_sql(conn,statement,params=None):
    evidence['schema_fixture_sql'].append(statement)
    return conn.execute(statement,params)

try:
    os.environ.clear(); os.environ.update(env)
    cluster.start(); cluster.create_database()
    with cluster.connect() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        check_sql(conn,'CREATE SCHEMA review_check')
        check_sql(conn,'CREATE TABLE review_check.t (a int NOT NULL,b int NOT NULL,CONSTRAINT bounds CHECK ((a>=0 AND a<=512) AND (b>=0 AND b<=a)))')
        first=helper.snapshot_catalog(conn)
        original=conn.execute("SELECT pg_get_constraintdef(oid,false) FROM pg_constraint WHERE conrelid='review_check.t'::regclass AND conname='bounds'").fetchone()[0]
        check_sql(conn,'ALTER TABLE review_check.t DROP CONSTRAINT bounds')
        conn.execute(sql.SQL('ALTER TABLE review_check.t ADD CONSTRAINT bounds {}').format(sql.SQL(original)))
        reparsed=conn.execute("SELECT pg_get_constraintdef(oid,false) FROM pg_constraint WHERE conrelid='review_check.t'::regclass AND conname='bounds'").fetchone()[0]
        second=helper.snapshot_catalog(conn)
        evidence['equivalent_check']={'original':original,'reparsed':reparsed,'raw_text_differs':original!=reparsed,'catalog_equal':first==second,'before_catalog':first,'after_catalog':second}
        assert first==second  # CREATE TABLE may already store a deparser fixed point.

        check_sql(conn,'ALTER TABLE review_check.t DROP CONSTRAINT bounds')
        check_sql(conn,'ALTER TABLE review_check.t ADD CONSTRAINT bounds CHECK ((a>=0 OR b>=0) AND a<=512)')
        grouped=helper.snapshot_catalog(conn)
        try:
            with conn.transaction(force_rollback=True):
                conn.execute('INSERT INTO review_check.t VALUES (600,-1)')
        except errors.CheckViolation:
            rejected=True
        else:
            rejected=False
        check_sql(conn,'ALTER TABLE review_check.t DROP CONSTRAINT bounds')
        check_sql(conn,'ALTER TABLE review_check.t ADD CONSTRAINT bounds CHECK (a>=0 OR (b>=0 AND a<=512))')
        different=helper.snapshot_catalog(conn)
        with conn.transaction(force_rollback=True):
            conn.execute('INSERT INTO review_check.t VALUES (600,-1)')
            accepted=conn.execute('SELECT count(*) FROM review_check.t').fetchone()[0]==1
        truth=conn.execute('SELECT ((a>=0 OR b>=0) AND a<=512),(a>=0 OR (b>=0 AND a<=512)) FROM (VALUES (600,-1)) AS v(a,b)').fetchone()
        evidence['different_or_grouping']={'grouped_constraint_hash':grouped['objects']['constraints'],'different_constraint_hash':different['objects']['constraints'],'catalog_differs':grouped!=different,'witness_row':[600,-1],'sql_truth_values':truth,'left_insert_rejected':rejected,'right_insert_accepted_then_rolled_back':accepted}
        assert rejected and accepted and truth==(False,True)
        assert grouped['objects']['constraints']!=different['objects']['constraints']
        assert conn.execute('SELECT count(*) FROM review_check.t').fetchone()[0]==0
        assert conn.execute("SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema() AND relname LIKE 'vka_catalog_%'").fetchone()[0]==0

    with cluster.connect() as conn:
        check_sql(conn,'CREATE TABLE public.hash_precision (doc jsonb NOT NULL,n numeric(30,20) NOT NULL)')
        check_sql(conn,'INSERT INTO public.hash_precision VALUES (%s::jsonb,%s::numeric)',('{"value":0.10000000000000000001}','0.10000000000000000001'))
        json_before=conn.execute('SELECT doc::text FROM public.hash_precision').fetchone()[0]
    before=tool.inventory(cluster)
    with cluster.connect() as conn:
        check_sql(conn,'UPDATE public.hash_precision SET doc=%s::jsonb',('{"value":0.10000000000000000002}',))
        json_after=conn.execute('SELECT doc::text FROM public.hash_precision').fetchone()[0]
        pg_diff=conn.execute('SELECT %s::jsonb <> %s::jsonb',(json_before,json_after)).fetchone()[0]
    changed_json=tool.inventory(cluster)
    with cluster.connect() as conn:
        check_sql(conn,'UPDATE public.hash_precision SET n=0.10000000000000000002')
    changed_numeric=tool.inventory(cluster)
    evidence['original_F2_precision']={'jsonb_before_text':json_before,'jsonb_after_text':json_after,'postgres_considers_jsonb_values_different':pg_diff,'before':before['tables']['public.hash_precision'],'after_jsonb':changed_json['tables']['public.hash_precision'],'after_numeric':changed_numeric['tables']['public.hash_precision'],'catalog_unchanged':before['catalog']==changed_json['catalog']==changed_numeric['catalog']}
    assert pg_diff and before['catalog']==changed_json['catalog']==changed_numeric['catalog']
    assert before['tables']['public.hash_precision']['sha256']!=changed_json['tables']['public.hash_precision']['sha256']
    assert changed_json['tables']['public.hash_precision']['sha256']!=changed_numeric['tables']['public.hash_precision']['sha256']
    evidence['outcome']='passed'
except BaseException as exc:
    evidence['outcome']='failed'
    evidence['exception_type']=type(exc).__name__
    raise
finally:
    try:
        evidence['cleanup']=cluster.cleanup()
        shutil.rmtree(config)
    finally:
        os.environ.clear(); os.environ.update(previous)
        (OUT/'helper-fixtures-v2.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps({'outcome':evidence['outcome'],'cleanup':evidence['cleanup']}))
