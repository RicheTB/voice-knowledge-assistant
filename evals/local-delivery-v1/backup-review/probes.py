"""Reviewer-only fault injection, always confined to fresh owned clusters."""
import importlib.util
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review')
summary = []

def load():
    spec = importlib.util.spec_from_file_location('reviewed_backup', REPO / 'scripts/verify_backup_restore.py')
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool

for number, scenario in enumerate(['schema', 'raw', 'column', 'budget', 'dump_failure', 'cleanup_failure'], 1):
    tool = load()
    tool.EVIDENCE = OUT / ('p' + str(number))
    record = {'scenario': scenario, 'script_sha256': tool.digest_file(REPO / 'scripts/verify_backup_restore.py')}
    restore = tool.restore_archive
    run_tool = tool.run_tool
    cleanup = tool.OwnedCluster.cleanup
    retained = []

    def injected_restore(cluster, archive, expected_hash, database=tool.DB_NAME):
        restore(cluster, archive, expected_hash, database)
        if archive.name != 'backup.dump' or database != tool.DB_NAME:
            return
        before = tool.inventory(cluster)
        with cluster.connect() as conn:
            if scenario == 'schema':
                conn.execute('ALTER TABLE vka_billing.operations DROP CONSTRAINT operations_response_id_key')
                conn.execute('DROP INDEX vka_billing.billing_operations_recover')
                conn.execute('ALTER TABLE vka_billing.operations ALTER COLUMN overrun DROP DEFAULT')
                record['injection'] = 'drop response_id uniqueness, recovery index, and overrun default after actual successful restore'
            elif scenario == 'raw':
                conn.execute('UPDATE vka_source.artifacts SET raw=set_byte(raw,0,get_byte(raw,0)#1)')
                record['injection'] = 'flip first byte of both originals, preserving length and stored SHA fields'
            elif scenario == 'column':
                conn.execute('ALTER TABLE vka_billing.operations ADD COLUMN reviewer_extra text')
                record['injection'] = 'add nullable column to billing operations'
            elif scenario == 'budget':
                conn.execute("UPDATE vka_billing.operations SET reserved_microusd=1 WHERE state='unknown'")
                record['injection'] = 'unknown reservation 20 -> 1'
        record['inventory_equal_after_injection'] = tool.inventory(cluster) == before
        if scenario == 'schema':
            from psycopg import sql
            with cluster.connect() as conn:
                with conn.transaction(force_rollback=True):
                    columns = [r[0] for r in conn.execute("SELECT attname FROM pg_attribute WHERE attrelid='vka_billing.operations'::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum").fetchall()]
                    expressions = [sql.Literal(uuid4()) if c in {'operation_id', 'dispatch_token'} else sql.Identifier(c) for c in columns]
                    conn.execute(sql.SQL("INSERT INTO vka_billing.operations ({}) SELECT {} FROM vka_billing.operations WHERE state='unknown'").format(sql.SQL(',').join(map(sql.Identifier, columns)), sql.SQL(',').join(expressions)))
                    record['duplicate_operation_for_same_response_accepted'] = conn.execute("SELECT count(*) FROM vka_billing.operations WHERE state='unknown'").fetchone()[0] == 2
            record['duplicate_probe_rolled_back'] = tool.inventory(cluster) == before

    def injected_run(binary, args, env, **kwargs):
        if scenario == 'dump_failure' and binary.name == 'pg_dump' and '--version' not in args:
            record['injection'] = 'raise static failure before pg_dump execution'
            raise tool.VerificationError('review_dump_failure')
        return run_tool(binary, args, env, **kwargs)

    def injected_cleanup(cluster):
        if scenario == 'cleanup_failure' and cluster.name == 'target':
            record['injection'] = 'simulate cleanup refusal before controlling target process; original cleanup attempted separately after report'
            retained.append(cluster)
            raise tool.VerificationError('review_cleanup_failure')
        return cleanup(cluster)

    tool.restore_archive = injected_restore
    tool.run_tool = injected_run
    tool.OwnedCluster.cleanup = injected_cleanup
    report_path = OUT / ('probe-' + scenario + '.json')
    try:
        code = tool.main(['--report', str(report_path)])
        report = json.loads(report_path.read_text())
        record.update(exit_code=code, status=report['status'], stage=report['stage'], error_code=report.get('error_code'), cleanup=report.get('cleanup'))
        if retained:
            c = retained[0]
            record['data_preserved_on_cleanup_failure'] = c.data.is_dir() and (c.data / 'PG_VERSION').exists()
            record['dump_preserved_on_cleanup_failure'] = (c.root.parent / 'backup.dump').is_file()
    finally:
        for c in retained:
            record['reviewer_followup_cleanup'] = cleanup(c)
            # Tool deliberately keeps dump/config after cleanup failure. They
            # belong solely to this reviewer, and are removed only after its
            # failure evidence and hashes have been saved.
            root = c.root.parent
            archive = root / 'backup.dump'
            record['retained_dump_sha256_before_cleanup'] = tool.digest_file(archive)
            archive.unlink()
            import shutil
            shutil.rmtree(root / 'config')
        summary.append(record)
        (OUT / 'probe-summary.json').write_text(json.dumps(summary, indent=2) + '\n')

expected = {'schema': (0, 'complete'), 'raw': (1, 'restore_inventory_compare'), 'column': (1, 'restore_inventory_compare'), 'budget': (1, 'restore_inventory_compare'), 'dump_failure': (1, 'pg_dump'), 'cleanup_failure': (1, 'cleanup')}
for record in summary:
    assert (record['exit_code'], record['stage']) == expected[record['scenario']], record
print(json.dumps(summary, indent=2))
