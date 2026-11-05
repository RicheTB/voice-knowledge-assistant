import hashlib
import json
import runpy
from pathlib import Path

repo = Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant')
evidence = Path('/private/tmp/vka-dev014-package-author')
script = repo / 'scripts/verify_source_package.py'
wheel = repo / 'dist/voice_knowledge_assistant-0.15.0-py3-none-any.whl'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
report = json.loads((evidence / 'run-sixth.json').read_text())
assert report['verifier_sha256'] == sha(script)
assert report['temporary_root_removed']
assert report['api_loopback_shutdown']['graceful_shutdown']
assert len(report['entrypoint_help']) == 10
assert report['parent_pythonpath_and_cwd_pollution_ignored']
assert report['app_factory']['factory_and_lifespan_without_io']
assert report['parser']['owned_fixture_wall_limit']
assert report['error']['message'] == 'enabled-app-routes-and-lifespan failed; see command stderr in report'
failed = [c for c in report['commands'] if c.get('returncode') not in (0, -15)]
assert len(failed) == 1 and 'ModuleNotFoundError: No module named \'httpx\'' in failed[0]['stderr']
module = runpy.run_path(str(script))
for name in ('NO_IO','LAUNCHER','INSTALL_PROBE','APP_PROBE','PARSER_PROBE'):
    compile(module[name], name, 'exec')
with (evidence / 'verify_source_package.frozen.py').open('xb') as f:
    f.write(script.read_bytes())
manifest = {'repository_write_set': ['scripts/verify_source_package.py'],
    'allowed_build_artifact': str(wheel),
    'verifier_sha256': sha(script), 'wheel_sha256': sha(wheel),
    'historical_DEV013_sha256': sha(repo/'scripts/verify_chat_package.py'),
    'author_run': 'run-sixth.json', 'author_run_status': report['status'],
    'author_run_report_sha256': sha(evidence/'run-sixth.json'),
    'pyproject_sha256': sha(repo/'pyproject.toml'), 'uv_lock_sha256': sha(repo/'uv.lock'),
    'resource_count': len(report['installed_resource_hashes']),
    'compiled_final_probe_programs': True}
with (evidence / 'freeze-manifest.json').open('x') as f:
    json.dump(manifest, f, indent=2)
    f.write('\n')
receipt = f'''# DEV014 package verifier author receipt

Status: implementation frozen; author source-package checks passed; overall tool intentionally exits 1 for one independent wheel runtime packaging defect. This is not independent review or final project acceptance.

## Authorized write set and SHA

- Only repository source write: `{script}` (new file).
- Frozen verifier SHA256: `{sha(script)}`.
- Exact frozen source copy: `{evidence / 'verify_source_package.frozen.py'}`.
- Allowed build artifact only: `{wheel}`; SHA256 `{sha(wheel)}`.
- No other repository source/config/docs/test edits, no Git commands, no Basic Memory access, no lock/dependency changes, no real external requests, no private keys read. Other authors may continue their separately owned files; this receipt does not claim the shared repository is globally unchanged.
- Historical DEV013 `scripts/verify_chat_package.py` was only read and remains at 0.14.0. Its observed SHA256 is in `freeze-manifest.json`.

## Implementation

- Standard-library author entrypoint with required new absolute `--report`; exclusive creation refuses existing files, dangling symlinks, relative paths and missing parents. Failed runs retain command output and cleanup status. `-O` is rejected.
- Fixed 0.15.0 wheel; source/wheel/installed equality of every current Python/SQL resource, explicit 003 SQL/source API/extraction/parser/parser supervision/fetch/downloader/fetch supervision/jobs/worker presence, immutable wheel snapshot and provenance, version and pypdf 6.21.4 check, fresh uv offline noneditable install and `uv pip check`, no pytest/ruff/numpy/onnxruntime/tokenizers/torch/transformers/sentence_transformers.
- Explicit source/default-off routes plus imports/search/workspace and separate optional chat factory check; synthetic Settings, no actual PG/Redis/model IO. Database constructors are real; connect entrypoints and Python network/asset IO are guarded. Factories and lifespans run without configured assets.
- Actual isolated parser CLI and production supervisor parse NFC/LF UTF8 plus a two-page text PDF created only in BytesIO, validating exact text/title/page_count/media/parser_version; invalid UTF8 exercises structured failure. Actual /bin/ps RSS sampling, private 0700/0600 permissions, all seven observed children reaped, four production parse directories removed, watchdog joined. Separate owned sleeping fixture tests 0.3s wall timeout, not real external content.
- Ten actual installed console help scripts run via `python -I` with correct argv forwarding; offline Worker --once; real loopback API live/ready/default routes and SIGTERM shutdown (-15 plus both completion log markers). Cwd and parent PYTHONPATH contain shadow modules/startup sentinels; actual isolated imports and child results remain clean. Bounded subprocess timeouts, owned group cleanup, disposable environments, signal unwinding and failure evidence.

## Commands and evidence

Working directory: `{repo}`. Python is existing `.venv/bin/python`; uv is `/Users/zyb/.local/bin/uv`. Exact child argv/cwd/returncodes/stdout/stderr are retained in JSON reports. No full project pytest/build acceptance was attempted.

- `.venv/bin/ruff check --no-cache scripts/verify_source_package.py` — PASS (`ruff-freeze.txt`).
- `.venv/bin/ruff format --no-cache --check scripts/verify_source_package.py` — PASS (`format-freeze.txt`).
- `/Users/zyb/.local/bin/uv build --offline --wheel` — initial sandbox cache access failed (`build-first.txt`), authorized escalation passed (`build-second.txt`); only dist wheel built.
- `.venv/bin/python -I scripts/verify_source_package.py --report {evidence / 'run-sixth.json'}` — exit 1 solely for current missing httpx when chat factory is enabled. Existing cache, loopback and owned-child /bin/ps access used authorized escalation.
- `.venv/bin/python -I {evidence / 'check_author.py'}` — PASS, embedded probe syntax, four report path rejection cases/no overwrite, actual owned subprocess timeout/reap (`author-checks.json`, `author-checks.log`). Final embedded programs also compiled when freezing.
- Frozen author run: `{evidence / 'run-sixth.json'}` / `run-sixth.log`: all {len(report['installed_resource_hashes'])} resources match, pypdf pinned, source app/lifespan passed, actual parsing/supervision passed, 10 CLI helps passed, offline worker passed, actual loopback/shutdown passed, PYTHONPATH pollution ignored, temporary root removed.

## Retained failures and remaining integration action

- `run-first.json`: revealed the real packaging defect: current runtime install contains httpx2 but `vka_core.agent_runtime` imports httpx; chat-enabled factory raises `ModuleNotFoundError: No module named 'httpx'`. The tool does not install a dev dependency to conceal this.
- `run-second.json`, `run-diagnostic.json`, `run-diagnostic-second.json`: author observation initially expected parser argv without the newly added `-B`; diagnostics localized that verifier assertion. Corrected to require `-I` and exact module/media tail while permitting `-B`; diagnostics removed from frozen tool.
- `run-third.json`: parser/source app passed; verifier console wrapper initially retained entry path as an argument. Corrected argv forwarding.
- `run-fourth.json`: uv local-wheel direct_url archive_info is empty, so an optional SHA metadata assertion was invalid. Corrected provenance validation to the exact already-hashed wheel snapshot URL plus full installed resource hashes.
- `run-fifth.json`: source/parser/10 help/worker and API lifespan passed, but verifier SIGTERM unwind hook changed API exit to 143. Corrected API launcher to restore SIG_DFL before Uvicorn owns/re-raises SIGTERM.
- `run-sixth.json`: all requested source-package functionality passes; separate chat-enabled factory still fails on missing httpx. Main must fix runtime import/dependency contract in its own files, rebuild final wheel, then rerun frozen tool with a NEW absolute report path. No package/runtime code outside this script was changed by this author.

## Limits and notification

Synthetic author validation only. No PG persistence/migrations, real web fetching, model inference, paid providers, full-project testing or independent review. RSS is sampled rather than an OS allocation guarantee; no security-sandbox claim. SIGKILL/host crash can prevent report completion/cleanup. Exact source/lock/wheel stability is checked for each run; main/reviewer changes after author run require rebuilding and rerunning.

The exposed send_message_to_thread tool rejected messaging the native ancestor and instructed using native collaboration/final completion. No native send_message tool is exposed here. This final receipt is returned through native completion to main; no substitute Git/BM/out-of-scope file notification was created.
'''
with (evidence / 'RECEIPT.md').open('x') as f:
    f.write(receipt)
print(json.dumps(manifest, indent=2))
