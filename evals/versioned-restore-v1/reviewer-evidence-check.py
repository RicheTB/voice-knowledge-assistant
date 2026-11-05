"""Read-only evidence inspection with system Python stdlib; never import the product."""
import hashlib
import json
import re
import stat
import zipfile
from datetime import datetime, timezone
from email.parser import Parser
from pathlib import Path

REPO = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
OUT = REPO / 'evals/versioned-restore-v1'
BASE = Path('/private/tmp/vka-dev029-zmuhapbc')
PROJECT = 'voice-knowledge-assistant'
checks = {}


def read(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('duplicate evidence key')
            value[key] = item
        return value
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def filehash(path):
    return digest(path.read_bytes())


def canonical(obj):
    return digest(json.dumps(obj, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=False, allow_nan=False).encode())


def check(name, condition):
    checks[name] = bool(condition)


upgrade = read(OUT / 'main-upgrade-pg.json')
failure = read(OUT / 'main-baseline-failure.json')
fixed = read(OUT / 'main-baseline-pg-fixed.json')
before = read(BASE / 'baseline-report.json')
sources = read(OUT / 'main-baseline-sources.json')
package = read(OUT / 'main-package-initial.json')
manifest = read(BASE / 'backup/manifest.json')
original = read(BASE / 'original/local.json')
restored = read(BASE / 'upgraded/local.json')
receipt = read(BASE / 'upgraded/upgrade-receipt.json')
reference = read(BASE / 'reference.json')
projection = read(BASE / 'restored.json')
comparison = read(BASE / 'comparison.json')
switch = read(OUT / 'main-environment-switch.json')
env_restored = read(OUT / 'main-environment-restored.json')
check('reports_success_and_versions', fixed['status'] == upgrade['status'] == 'passed'
      and fixed['package_version'] == '0.26.0' and upgrade['package_version'] == '0.27.0')
check('baseline_private_report_matches_archived_fixed_report',
      all(fixed[k] == v for k, v in before.items()))
check('first_failure_retained_and_script_hash_matches', failure['status'] == 'failed'
      and failure['error_type'] == 'UndefinedTable'
      and failure['fixture_script_sha256'] == filehash(OUT / 'main-normal-upgrade-initial.py'))
check('explicit_resume_recorded', fixed['resumed_after_probe_table_name_fix'] is True
      and before['resumed_after_probe_table_name_fix'] is True)
check('manifest_digest_cross_binding', filehash(BASE / 'backup/manifest.json') ==
      before['manifest_sha256'] == fixed['manifest_sha256'] == receipt['backup_manifest_sha256'])
check('source_original_config_digest_unchanged', filehash(BASE / 'original/local.json') ==
      before['original_config_sha256'] == fixed['original_config_sha256'])
dump = BASE / 'backup/database.dump'
check('dump_bytes_and_digest_match_manifest_and_report',
      manifest['dump'] == before['backup']['dump'] == fixed['backup']['dump'] ==
      {'sha256': filehash(dump), 'bytes': dump.stat().st_size})
check('receipt_on_disk_matches_report', receipt == upgrade['upgrade_receipt'])
check('snapshot_timestamp_bound', manifest['snapshot_at'] == receipt['source_snapshot_at'] ==
      upgrade['upgrade']['snapshot_at'] == fixed['backup']['snapshot_at'])
check('source_FORMAT3_version_and_flags', manifest['format'] == 3 and
      manifest['package_version'] == '0.26.0' and manifest['credentials_included'] is False
      and manifest['external_reconciliation_required'] is True)
check('new_root_ready_held_separate_identity', restored['ready'] is True and
      restored['restore_hold'] is True and restored['root'] == str(BASE / 'upgraded') and
      original['root'] == str(BASE / 'original') and original['system_id'] != restored['system_id'])
check('ordinary_restore_target_absent', not (BASE / 'must-not-exist').exists())
check('no_copied_dump_left', not (BASE / 'upgraded/restore-input.dump').exists())
check('pidfiles_absent_at_read_time', not any((BASE / n / 'pgdata/postmaster.pid').exists()
                                             for n in ('original', 'upgraded')))
check('private_permissions', all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in
      (BASE / 'backup/manifest.json', dump, BASE / 'original/local.json',
       BASE / 'upgraded/local.json', BASE / 'upgraded/upgrade-receipt.json',
       BASE / 'reference.json', BASE / 'restored.json', BASE / 'comparison.json')))
check('recorded_facts_identical', before['facts'] == fixed['facts'] == upgrade['facts'])

old_art, new_art = manifest['artifacts'], restored['prerequisites']
check('original_prerequisites_match_manifest', original['prerequisites'] == old_art)
check('immutable_artifacts_equal', all(old_art[k] == new_art[k] for k in
      ('python', 'assets', 'snapshot_helper')))
external = lambda x: {k: v for k, v in x.items() if k != PROJECT}
check('installed_maps_exact_66_external', len(external(old_art['installed'])) == 66 and
      external(old_art['installed']) == external(new_art['installed']) and
      old_art['installed'][PROJECT] == '0.26.0' and new_art['installed'][PROJECT] == '0.27.0')
environments = [read(BASE / f'environment-{name}.json') for name in ('before', 'baseline', 'target')]
check('installed_environment_snapshots_match_artifacts',
      environments[1] == old_art['installed'] and environments[2] == new_art['installed'] and
      all(external(e) == external(old_art['installed']) for e in environments))

source_resources, target_resources = {}, {}
for wheel, expected, target in ((Path(sources['baseline_wheel']), sources['baseline_wheel_sha256'], source_resources),
                                (Path(package['wheel']), package['sha256'], target_resources)):
    label = 'baseline' if target is source_resources else 'target'
    check(label + '_wheel_digest', filehash(wheel) == expected)
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.split('/')[0] in ('vka_core', 'vka_api', 'vka_worker') and name.endswith(('.py', '.sql')):
                target[name] = digest(archive.read(name))
        metadata = Parser().parsestr(archive.read(next(n for n in archive.namelist()
                                                    if n.endswith('.dist-info/METADATA'))).decode())
        check(label + '_wheel_version', metadata['Version'] == ('0.26.0' if label == 'baseline' else '0.27.0'))
check('old_wheel_resources_match_actual_manifest', source_resources == manifest['resources'])
check('source_resource_receipt_digest', canonical(source_resources) == receipt['source_resources_sha256'])
check('target_resource_receipt_digest', canonical(target_resources) == receipt['target_resources_sha256'])
current_resources = {}
for package_name, folder in (('vka_core', 'packages/core/vka_core'),
                             ('vka_api', 'apps/api/vka_api'), ('vka_worker', 'apps/worker/vka_worker')):
    root = REPO / folder
    for path in root.rglob('*'):
        if path.is_file() and path.suffix in ('.py', '.sql') and '__pycache__' not in path.parts:
            current_resources[package_name + '/' + str(path.relative_to(root))] = filehash(path)
check('current_source_equals_target_wheel_resources', current_resources == target_resources)
sqls = lambda r: {k: v for k, v in r.items() if k.endswith('.sql')}
check('SQL_resources_unchanged', bool(sqls(source_resources)) and
      sqls(source_resources) == sqls(target_resources))
migrations = {}
for schema, folder in (('vka_queue', 'sql'), ('vka_vector', 'vector_sql'),
                       ('vka_chat', 'chat_sql'), ('vka_billing', 'billing_sql')):
    prefix = 'vka_core/' + folder + '/'
    migrations[schema] = {k[len(prefix):]: v for k, v in target_resources.items()
                          if k.startswith(prefix) and k.endswith('.sql') and '/' not in k[len(prefix):]}
check('migration_map_matches_wheels_and_manifest', migrations == manifest['migrations'])
for name, expected in sources['source_sha256'].items():
    check('baseline_public_source_' + name, filehash(BASE / 'baseline-code' / name) == expected)
for key, relative in (('launcher', 'scripts/local_mvp.py'), ('snapshot_helper', 'scripts/pg_snapshot.py'),
                      ('pyproject', 'pyproject.toml'), ('uv_lock', 'uv.lock')):
    for label, artifact, root in (('old', old_art, BASE / 'baseline-code'), ('new', new_art, REPO)):
        path = root / relative
        check(label + '_artifact_' + key, artifact[key] == {'sha256': filehash(path), 'bytes': path.stat().st_size})
assets = Path(restored['assets'])
check('asset_manifest_bytes_match_recorded_artifact', new_art['assets'] ==
      {'sha256': filehash(assets), 'bytes': assets.stat().st_size})
web_root = Path(restored['web_dist'])
web = {str(p.relative_to(web_root)): {'sha256': filehash(p), 'bytes': p.stat().st_size}
       for p in web_root.rglob('*') if p.is_file()}
check('actual_web_equals_old_and_new_bound_artifact', web == old_art['web'] == new_art['web'])
changes = sorted(['installed', 'python_resources'] + [k for k in
                 ('launcher', 'pyproject', 'uv_lock', 'web') if old_art[k] != new_art[k]])
check('policy_receipt_matches_observed_changes', receipt['policy'] == {
      'source_version': '0.26.0', 'target_version': '0.27.0', 'allowed_changes': changes,
      'restore_hold': True, 'external_reconciliation_required': True})

for label, snapshot in (('reference', reference), ('restored', projection)):
    check(label + '_snapshot_canonical_digest', snapshot['sha256'] ==
          canonical({k: v for k, v in snapshot.items() if k != 'sha256'}))
    operations = snapshot['tables']['operations']
    check(label + '_unknown_still_reserved', len(operations) == 1 and
          operations[0]['state'] == 'unknown' and operations[0]['reserved_microusd'] == 20
          and operations[0]['actual_microusd'] is None)
    check(label + '_monthly_reservation_unchanged', len(snapshot['tables']['months']) == 1 and
          snapshot['tables']['months'][0]['reserved'] == 20 and snapshot['tables']['months'][0]['spent'] == 0)
check('projection_rows_exactly_equal', reference['tables'] == projection['tables'])
check('projection_same_origin', reference['instance_id'] == projection['instance_id'] == comparison['instance_id']
      and reference['owner_id'] == projection['owner_id'] == comparison['owner_id'] == 'local')
check('comparison_binds_snapshot_digests', comparison['reference_sha256'] == reference['sha256']
      and comparison['restored_sha256'] == projection['sha256'])
check('comparison_file_equals_report', comparison == upgrade['comparison'])
check('comparison_hold_unknown_limits', comparison['safe_to_resume'] is False and
      comparison['modifies_restore_hold'] is False and comparison['external_verification_required'] is True
      and comparison['equal_projection'] is True and comparison['unresolved']['reference'] ==
      comparison['unresolved']['restored'] and len(comparison['unresolved']['restored']) == 1)

site = REPO / '.venv/lib/python3.11/site-packages'
actual_installed = {}
for meta in site.glob('*.dist-info/METADATA'):
    item = Parser().parsestr(meta.read_text())
    name = re.sub(r'[-_.]+', '-', item['Name'].lower())
    if name in actual_installed and actual_installed[name] != item['Version']:
        raise ValueError('conflicting metadata')
    actual_installed[name] = item['Version']
check('current_metadata_files_027_and_external_unchanged', actual_installed[PROJECT] == '0.27.0'
      and external(actual_installed) == external(new_art['installed']))
direct = read(site / 'voice_knowledge_assistant-0.27.0.dist-info/direct_url.json')
check('current_direct_url_is_repository_editable', direct.get('dir_info', {}).get('editable') is True
      and direct['url'] == REPO.as_uri())
check('recorded_editable_preflight_passed', env_restored['status'] == 'passed' and
      env_restored['package_version'] == '0.27.0' and env_restored['preflight']['ready'] is True
      and all(c['ok'] for c in env_restored['preflight']['checks']))
check('recorded_wheel_switch_consistent', switch['import_from_wheel'] is True and
      switch['external_distributions_unchanged'] == 66 and
      switch['target_policy_sha256'] == target_resources['vka_core/upgrade_policy.py'])

deletion_report = read(OUT / 'main-deletion-receipt.json')
deletion_path = BASE / 'upgraded-deletion-receipt.json'
deletion = read(deletion_path)
check('deletion_report_passed_existing_get_command', deletion_report['status'] == 'passed'
      and deletion_report['command'].startswith('deletion-receipt '))
check('deletion_disk_receipt_equals_archived_receipt', deletion == deletion_report['receipt'])
check('deletion_receipt_digest', filehash(deletion_path) == deletion_report['receipt_sha256'])
check('deletion_receipt_private_permissions', stat.S_IMODE(deletion_path.stat().st_mode) == 0o600)
check('deletion_is_existing_purged_receipt', deletion['state'] == 'purged'
      and deletion['backup_cleanup_required'] is True)
for label, snapshot in (('reference', reference), ('restored', projection)):
    matches = [row for row in snapshot['tables']['deletions']
               if row['topic_id'] == deletion['topic_id'] and row['request_key'] == deletion['key']]
    check(label + '_deletion_exact_key_and_original_time', len(matches) == 1 and
          datetime.fromisoformat(matches[0]['purged_at']) == datetime.fromisoformat(deletion['purged_at']))
check('deletion_report_preserves_hold_and_normal_stop', deletion_report['restore_hold'] is True
      and deletion_report['all_owned_pg_stopped'] is True and restored['restore_hold'] is True)
check('deletion_archival_KeyError_correction_retained',
      'KeyError' in deletion_report['archival_probe_correction'] and
      'was not rerun' in deletion_report['archival_probe_correction'])
check('reports_no_external_calls', upgrade['external_calls'] == fixed['external_calls'] ==
      failure['external_calls'] == deletion_report['external_calls'] == 0)
prior = read(OUT / 'reviewer-evidence-checks.json')
check('upgraded_config_unchanged_since_prior_readonly_check',
      filehash(BASE / 'upgraded/local.json') == prior['private_evidence_digests_only']['upgraded/local.json'])
for line in (OUT / 'reviewer-source-sha256.txt').read_text().splitlines():
    expected, name = line.split('  ', 1)
    check('frozen_hash_' + name, filehash(REPO / name) == expected)

report = {
    'phase': 'real_evidence_readonly_final_limited_signoff',
    'checked_at_utc': datetime.now(timezone.utc).isoformat(),
    'execution': 'system Python stdlib only; file reads; no product imports, venv execution, services, network or signals',
    'status': 'passed' if all(checks.values()) else 'failed',
    'checks': checks,
    'counts': {'passed': sum(checks.values()), 'total': len(checks),
               'source_resources': len(source_resources), 'target_resources': len(target_resources),
               'SQL_resources': len(sqls(source_resources)), 'manifest_inventory_entries': len(manifest['inventory'])},
    'evidence_sha256': {p.name: filehash(p) for p in (
        OUT / 'main-upgrade-pg.json', OUT / 'main-baseline-failure.json', OUT / 'main-baseline-pg-fixed.json',
        OUT / 'main-environment-switch.json', OUT / 'main-environment-restored.json',
        OUT / 'main-normal-upgrade-initial.py', OUT / 'main-normal-upgrade.py',
        OUT / 'main-deletion-receipt.json')},
    'private_evidence_digests_only': {name: filehash(BASE / name) for name in (
        'baseline-report.json', 'backup/manifest.json', 'backup/database.dump', 'original/local.json',
        'upgraded/local.json', 'upgraded/upgrade-receipt.json', 'reference.json', 'restored.json', 'comparison.json',
        'upgraded-deletion-receipt.json')},
    'boundary': 'No independent live DB query. Facts/catalog equality relies on the reviewed launcher completing its exact verification, corroborated by the main PG report, pinned wheels, manifest and projection evidence. Pidfile absence is a filesystem observation, not a process census. Model weight bytes were not independently reread; main validate_inputs verifies them.',
    'pending': [],
}
(OUT / 'reviewer-evidence-checks.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
print(json.dumps({'status': report['status'], 'counts': report['counts'],
                  'failed_checks': [k for k, v in checks.items() if not v]}, ensure_ascii=False))
