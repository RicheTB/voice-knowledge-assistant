# DEV011 round 2 review — backend recheck, frontend still unfrozen

No final delivery signoff. Baseline HEAD remains a6123e5bd24dcffd267a86424365e90011778efb; reviewed files are still working-tree changes. Exact source hashes and client snapshot hashes are in `round2-results.json`.

## P2: encoded trailing newline bypasses the public shell boundary

Affected: `apps/api/vka_api/local_http.py:34–42` and `/app` registration in `apps/api/vka_api/web_routes.py`.

LocalHTTP protects exact `/app` and prefix `/app/`. `/app%0a` decodes to `/app\n`, so middleware skips its loopback, Host, Origin, query/body limits and security-header wrapper. Starlette's generated exact route uses `$`, which matches immediately before a final newline; the `/app` route still runs.

Observed with the actual app via httpx ASGITransport, no TCP listener/network:

- Peer `192.0.2.10`, Host `evil.invalid:8000`, Origin `https://evil.invalid`, GET `/app%0a`: **200 HTML**, instead of denial.
- Same result with uppercase `%0A`.
- GET `/app%0a?asset=assets/entry-a.js`: **200 JavaScript**, bypassing query prohibition. The `/app` endpoint's optional `asset` argument is populated from query when not a path parameter.
- These responses bypass the security-header wrapper (no CSP/no-store). The ordinary `/app/` boundary tests continue to pass.

Impact is the explicitly promised shell boundary, including a bad-Host request from a local connection; the actual server still binds loopback. No business authorization bypass or private-data disclosure demonstrated. Do not describe this as a remote public listener or a private database leak.

Fix recommendation: reject decoded control characters before route dispatch (or enforce an equivalent exact route boundary), and retain tests for newline aliases. Merely testing dot traversal or external symlinks misses this route/middleware mismatch.

`test_public_shell_paths.py`: **23 passed / 3 failed in 0.87s** after narrowing the finding to the actual boundary bypass. Earlier exploratory run had one overly strict expectation that `/app/assets/a.js%0a` must be 404; framework matching yielded 503 for missing a.js. That status-only discrepancy is not reported as a security defect.

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-shell-alias \
  /private/tmp/vka-dev011-review/test_public_shell_paths.py
```

Passing cases include raw ASGI dot segments (without httpx normalization), encoded slashes and percent encodings, protected business paths retaining 401, hidden/nested asset rejection, external directory symlinks, symlink loops, directories and FIFOs. Regular trusted build files are the intended filesystem trust boundary; no unsupported promise of resisting another same-user filesystem writer is assumed.

## P2: parent migration retains PG environment defaults

Affected: `scripts/workspace_fixture.py:42–43,79–80`.

The fixture builds a cleaned `env` for initdb/pg_ctl, but its parent process runs `WorkspaceRepository(dsn).migrate()` using the original process environment. The DSN specifies `host=/owned/socket`, user and dbname but omits `hostaddr`, `port` and `service`. Psycopg's installed connection-option resolver still reads inherited `PGHOSTADDR`, `PGPORT` and `PGSERVICE` at this call site. These can alter the connection target or service configuration, defeating the intended isolation of the migration from other services.

Offline reproduction invokes actual fixture main with external programs, API and repository IO replaced by boundary spies. At migration, real psycopg option resolution observes synthetic `hostaddr=192.0.2.99`, `port=6543`, `service=unrelated-service`, while the initdb/pg_ctl child env is correctly clean. No real service, user config, network address, model or database was accessed. The test proves environment inheritance, not an actual wrong-database write.

Fix recommendation: execute migration in the same cleaned subprocess environment, or remove/restore inherited PG environment around the in-process migration. Preserve the generated explicit DSN. Keep the parent process from loading unrelated libpq service settings.

`test_fixture_boundary.py`: **2 passed / 1 failed in 0.24s**. Passing checks: newly generated private root/socket/marker/control/upload permissions; only synthetic TEXTS uploads; stdout contains only control-file path; owned-data commands; child PG env cleaned; normal cleanup; stop failure preserves owned files for recovery.

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-fixture \
  /private/tmp/vka-dev011-review/test_fixture_boundary.py
```

If the repair changes migration to a subprocess, adapt the spy to inspect that subprocess's actual env/command rather than interpreting a missing parent call as success.

## Integrated independent tests: semantic verification passed

Compared ASTs (excluding source positions) of all top-level test/fixture/helper functions:

- Original test_offline_review.py → tests/test_workspace_independent.py: function names and ASTs identical.
- Original test_pg_review.py → tests/integration/test_workspace_independent_pg.py: function names and ASTs identical. Module-level absolute fixture import removed as intended; normal repository pg_dsn fixture now supplies the same lifecycle.

Machine-readable comparison: `integration-semantics.json`. The guarded fixture creates/drops only generated per-test database names in the explicitly supplied scratch cluster; the coordinator's cluster harness sanitizes the environment for its pytest subprocess. Standalone manual callers must still supply the authorized scratch context; no reviewer PG run is claimed.

The integrated 26 offline cases passed again in the combined raw-path exploratory run (49 passes overall, one exploratory status expectation failure described above).

## Frontend repair and SearchPanel independent probes: 8 passed

`client-round2/` contains unmodified copies of Jobs.tsx, SearchPanel.tsx, api.ts, ui.tsx, contracts.ts and independent tests. Hashes are recorded; earlier failing client snapshot remains in `client/`.

- Previously reported polling failure is repaired: background→foreground after error makes no new GET. The same original independent test now passes.
- Resolve request strips profile_id and contains only generation_id/index_revision/data_revision.
- Resolve 409 removes both candidate text and previously verified text.
- Missing evidence clears the whole candidate result.
- HTML-shaped source text renders literally in PRE; no IMG element is created.
- Late resolve success and late 409 cannot replace or clear a newer query's evidence.
- Previous Api tests still pass: late abandoned-topic 401, delayed JSON after logout, unknown mutation timeout without POST retries.

```sh
cd /private/tmp/vka-dev011-review/client-round2
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/vitest/vitest.mjs \
  run --config /private/tmp/vka-dev011-review/client-round2/vitest.config.mjs
```

Result: **8 passed in 1.14s**, no actual browser/UI rendering acceptance claimed. Refresh source snapshots and hashes before validating further author changes.

## Coordinator evidence read, not rerun or relabeled

Read evals/workspace-v1 originals: 1744 complete offline passes, 59 process-permission subset passes, 161 PG passes/4 explicit dedicated-Redis skips and queued-task restart persistence. Package report records 0.12.0 wheel SHA256 88d574a56b4332c7b527c38dd253d568b0a0dfbf5d9e6310bce19c6fd366c9cd and installed 004 resource hashes. These are coordinator evidence, separate from independent results above. After fixes affecting packaged files, rebuild and replace package evidence before final freeze/signoff.
