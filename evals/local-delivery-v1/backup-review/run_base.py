"""Independent replay: original module, redirected evidence, read-only audit hooks."""
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = Path('/private/tmp/vka-dev015-backup-review')
spec = importlib.util.spec_from_file_location('reviewed_backup', REPO / 'scripts/verify_backup_restore.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
tool.EVIDENCE = OUT / (sys.argv[1] + '-evidence')
audit = {'scope': 'original source; only EVIDENCE reassigned; start/stop/restore hooks add read-only observations', 'clusters': [], 'restores': []}
original_start = tool.OwnedCluster.start
original_stop = tool.OwnedCluster.stop
original_restore = tool.restore_archive
original_run_tool = tool.run_tool
inherited_home = os.environ.get('HOME')

def run_tool(binary, args, env, **kwargs):
    audit.setdefault('environment', []).append({'binary': binary.name, 'home_preserved': env.get('HOME') == inherited_home, 'work_dir': env.get('DEV015_WORK_DIR'), 'passfile_mode': oct(stat.S_IMODE(Path(env['PGPASSFILE']).stat().st_mode)), 'passfile_empty': Path(env['PGPASSFILE']).read_bytes() == b'', 'inherited_pg_host_removed': 'PGHOST' not in env, 'inherited_vka_removed': not any(k.startswith('VKA_') for k in env)})
    return original_run_tool(binary, args, env, **kwargs)

def start(self):
    original_start(self)
    with self.connect('postgres') as conn:
        identity = conn.execute('SELECT system_identifier::text FROM pg_control_system()').fetchone()[0]
        settings = dict(conn.execute("SELECT name,setting FROM pg_settings WHERE name IN ('data_directory','unix_socket_directories','listen_addresses','unix_socket_permissions')").fetchall())
    audit['clusters'].append({'name': self.name, 'identity': identity, 'settings': settings, 'root_mode': oct(stat.S_IMODE(self.root.stat().st_mode)), 'socket_mode': oct(stat.S_IMODE(self.socket.stat().st_mode)), 'pid': int((self.data / 'postmaster.pid').read_text().splitlines()[0])})

def stop(self):
    original_stop(self)
    audit.setdefault('stops', []).append({'name': self.name, 'postmaster_pid_absent': not (self.data / 'postmaster.pid').exists()})

def restore(cluster, archive, expected_hash, database=tool.DB_NAME):
    try:
        original_restore(cluster, archive, expected_hash, database)
    except BaseException as exc:
        audit['restores'].append({'archive': archive.name, 'result': type(exc).__name__, 'code': str(exc) if isinstance(exc, tool.VerificationError) else None})
        raise
    with cluster.connect(database) as conn:
        operations = conn.execute('SELECT state,reserved_microusd,actual_microusd FROM vka_billing.operations ORDER BY state').fetchall()
        counts = conn.execute("SELECT (SELECT count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname LIKE 'vka_%'),(SELECT count(*) FROM pg_indexes WHERE schemaname LIKE 'vka_%')").fetchone()
    audit['restores'].append({'archive': archive.name, 'result': 'success', 'operations': operations, 'constraint_count': counts[0], 'index_count': counts[1]})

tool.OwnedCluster.start = start
tool.OwnedCluster.stop = stop
tool.restore_archive = restore
tool.run_tool = run_tool
try:
    exit_code = tool.main(['--report', str(OUT / (sys.argv[1] + '.json'))])
finally:
    (OUT / (sys.argv[1] + '-audit.json')).write_text(json.dumps(audit, indent=2, default=str) + '\n')
raise SystemExit(exit_code)
