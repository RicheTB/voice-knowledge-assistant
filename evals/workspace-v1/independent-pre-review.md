# DEV011 independent pre-review — not final signoff

Read-only repository: `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`.
Baseline HEAD: `a6123e5bd24dcffd267a86424365e90011778efb`.
Branch requested: `task/DEV-011-local-workspace`.
The implementation is still in progress. HEAD is the baseline, **not** a signed delivery hash.
Per-file working-tree and tested client snapshot SHA256 values are in `pre-review-manifest.json`.

Read AGENTS, README, CONTRIBUTING, ARCHITECTURE and docs/tasks/DEV-011.md before review.
No repository/Git/BM files changed by reviewer. No DB started or connected, no network/model calls.
All reviewer files and test output directories are under this directory; Python bytecode and pytest cache disabled.

## Reproduced finding

**P2 — Polling resumes automatically after an error on visibility change.**

Location: `apps/client/src/Jobs.tsx:42–48` in the snapshot recorded in the manifest.
After GET jobs fails, catch displays “自动轮询已停止，请显式刷新” but does not latch an error stop.
The visibility handler unconditionally calls `poll()` when document.hidden becomes false.
Reproduction: mount Jobs → synthetic rejected fetch → verify the error notice → dispatch hidden and visible visibilitychange events without pressing refresh.
Expected by DEV011 §6: one request until explicit refresh. Observed: two fetch calls.
Impact: failed automatic polling resumes without the promised user action, repeats failing service access and clears/replaces the error state. No write retry or data leak was observed.
Suggested repair: distinguish temporary visibility pause from an error stop, and clear the latter only on explicit refresh (with a deliberate policy for a newly submitted task).

The independent test is `client/polling.test.tsx`. Source copies are unmodified snapshots, not reimplementations.
It failed twice consistently; latest combined run: **3 passed / 1 failed**.

```sh
cd /private/tmp/vka-dev011-review/client
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client/node_modules/vitest/vitest.mjs \
  run --config /private/tmp/vka-dev011-review/client/vitest.config.mjs
```

To verify a repair, first refresh the copies of Jobs.tsx/api.ts/contracts.ts/ui.tsx from apps/client/src into this directory, record their hashes, and rerun. Re-running the original snapshot alone cannot sign off a fix.

## Independent offline backend probes

**26 passed in 0.77s.** Real FastAPI/LocalHTTP/routes, synthetic build files and repository boundary stubs; DB/socket connect patched to fail. Includes public shell GET/HEAD and headers, nonloopback/Host/Origin/method/body/query/encoding rejection, encoded traversal and escaping symlink rejection, business auth retained, owner from server configuration, malformed/duplicate/foreign query and JSON, unexpected private response fields fail closed, storage mutation unknown vs read unavailable, and eight cancelled DB-thread waits retaining capacity until completion.

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-offline \
  /private/tmp/vka-dev011-review/test_offline_review.py
```

## Existing affected regression executed independently

**589 passed in 5.62s.** This is the named subset, not the complete suite or supervisor tests.

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-regression \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_workspace.py \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_local_http.py \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_http_independent.py \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_import_routes.py \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_search_routes.py
```

## Independent asynchronous client boundary probes

Three passing tests in `client/async.test.ts` exercise the actual Api/Requests snapshot:

- Late 401 for an abandoned topic cannot log out the current session.
- Logout during delayed response.json discards the eventual private body.
- Mutation timeout is classified unknown, with exactly one fetch even after more clock time.

No actual browser acceptance claimed; coordinator owns that work. SearchPanel was not yet present when examined; its absence is not raised as a defect in this pre-review.

## Real PostgreSQL probes provided, not executed by reviewer

`test_pg_review.py` imports the repository's existing guarded pg_dsn fixture. The coordinator must provide its own disposable cluster via PGTEST_DSN and PGTEST_CLUSTER_ROOT. The fixture requires `/private/tmp/vka-pg-*`, matching socket path and `DEV002_TEST_CLUSTER` marker, creates isolated per-test databases, and cleans those databases afterwards. It does not start a cluster.

Three probes supplement the main tests:

1. 52 sources per owner: 50-entry cutoff, tombstones bring list exactly to 50, current-version pointer/hash/char_count update, other owner unaffected, no body in outputs.
2. Mixed ASCII IDs across pagination, queued-only topic union, competing create names produce one success/one conflict with unchanged data/index revisions.
3. 23 cancelled jobs forced to the same created_at: deterministic UUID tie-break, 20-entry cutoff and owner isolation, no private receipt fields.

Coordinator command (only inside its authorized scratch-cluster context):

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-real-pg \
  /private/tmp/vka-dev011-review/test_pg_review.py
```

Reviewer safety check used `env -u PGTEST_DSN -u PGTEST_CLUSTER_ROOT` and returned **3 skipped in 0.12s**. These skips are **not** database verification.

## Review conclusions and remaining work

No actionable backend defect reproduced in the examined increment. SQL owner constraints, C collation cursor, bounded result sets, label-table compatibility, metadata projections and revision-sensitive indexed/result_current logic look consistent with the ticket. Real SQL behavior remains subject to coordinator-run PG evidence.

Await the coordinator's explicit final freeze before final review. Recheck changed files/hashes, repaired polling behavior, completed SearchPanel (409/missing clears all relevant stale text; snapshot excludes profile_id; late-query responses), built assets under CSP, package SQL resources, real PG/browser evidence, and required documentation. Do not treat this pre-review or its baseline HEAD as final approval or rejection.
