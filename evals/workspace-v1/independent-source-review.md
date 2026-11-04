# DEV011 source review passed — final delivery freeze still to reconcile

Reviewer: Noether. Read-only review of task/DEV-011-local-workspace.
All previously reproduced P2 findings are fixed and independently rechecked. No additional actionable defect found in the reviewed backend/client source set.

**This approval covers the exact source files in reviewed-source-manifest.json, not the old Git baseline HEAD or an as-yet-unprovided final delivery commit.** The task's final freeze, integrated regression, browser evidence and documentation/release completion remain coordinated by the main Codex.

Reviewed 40-file set SHA256: `2deed01d1214413964f72a402930f1a5b535ea75e48a674cf2f8ce41056f7157` (hash rule and individual hashes in the manifest).

## Closed findings and final probes ready to copy

1. `/app%0a` route/middleware mismatch: decoded C0/DEL are rejected before dispatch as 400 invalid_path; the root route now calls a dedicated serve_root without asset query binding. Original bad-peer/Host/Origin and query alias reproductions now fail closed.
2. Fixture migration environment: migrate_owned removes all inherited PG variables during actual parent migration and restores them in finally. Both success and synthetic migration exception preserve the original parent PG environment; unrelated VKA environment is unchanged.
3. Polling after error: failed guard prevents visibility transitions from automatically retrying. The repaired case and explicit refresh are covered by the current client suite.

Ready-to-copy files, all under `/private/tmp/vka-dev011-review/`:

- `test_public_shell_paths.py`: 26 raw-path/static-file probes. Main may change helper imports to the existing independent workspace test module.
- `test_fixture_boundary.py`: 3 offline fixture probes, now including success **and exception** environment restoration inside the first test. Main may change REPO to Path(__file__).resolve().parents[1].
- `test_offline_review.py`: original 26 probes with exactly one expected-status adjustment for `%00`: **400 and exact invalid_path JSON**, rather than 404/503. Apply the same small adjustment to the already integrated tests/test_workspace_independent.py.

No runtime boundary was weakened to make a test pass. The first post-fix run was 53 passed / 2 failed because those two old NUL status assertions expected 404; both were precisely updated for the newly agreed early 400 contract. After adjustment: **55 passed in 1.17s**. Ruff check using the repository pyproject.toml passed; both new files were formatted using that configuration. Handoff file SHA256 values are in reviewed-source-manifest.json.

```sh
cd /private/tmp/vka-dev011-review
PYTHONDONTWRITEBYTECODE=1 /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python \
  -m pytest -q -p no:cacheprovider --basetemp=/private/tmp/vka-dev011-review/pytest-round3-final \
  /private/tmp/vka-dev011-review/test_public_shell_paths.py \
  /private/tmp/vka-dev011-review/test_fixture_boundary.py \
  /private/tmp/vka-dev011-review/test_offline_review.py
```

All tests above are offline. Fixture tests exercise real orchestration with process/DB/API boundary spies and synthetic files; they do not start or connect a PostgreSQL instance.

## Completed frontend review and independent rebuilding

Reviewed all 28 project source/config/test/lock/documentation files; copied an exact source snapshot to `client-final/`, excluding node_modules and dist. Reused installed dependency files read-only through a symlink. Build/test caches and outputs are explicitly under this review directory; no npm install/network or repository write occurred.

Reviewed session/credential lifetime, async cancellation and late replies, owner-free endpoint construction, topic pagination/unknown creation, stable editable source IDs and full-batch validation, unknown submission keys across topic changes, GET recovery and cancellation, single active polling and visibility/error states, SearchPanel snapshots/409/missing/text rendering, narrow-layout rules, keyboard focus, CSP-compatible script/style usage, and locked dependencies. The lockfile has 139 package entries; every resolved artifact uses registry.npmjs.org and has an integrity hash. This is not an online dependency vulnerability audit.

Current source still matches the snapshot recorded in client-final-source-manifest.json.

Independent execution:

- Author's complete client suite: **24 passed in 1.72s**.
- Strict TypeScript check: exit 0.
- Vite production build: exit 0, 25 modules transformed.
- Four additional independent SearchPanel probes against the current copied source: **4 passed in 1.20s**. These include previously verified text being cleared by 409, missing/XSS literal text, and delayed success/409 unable to overwrite or clear newer query results.

Commands (review.config.mjs imports the copied author configuration, overriding only root/cache location; runner avoids writing bundled config caches through the node_modules symlink):

```sh
cd /private/tmp/vka-dev011-review/client-final
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node node_modules/vitest/vitest.mjs \
  run --config review.config.mjs --configLoader runner \
  --fsModuleCachePath /private/tmp/vka-dev011-review/client-final/.vitest-cache
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node node_modules/typescript/bin/tsc --noEmit -p tsconfig.json
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node node_modules/vite/bin/vite.js \
  build --config review.config.mjs --configLoader runner
/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/node node_modules/vitest/vitest.mjs \
  run independent/search.test.tsx --config review.config.mjs --configLoader runner \
  --fsModuleCachePath /private/tmp/vka-dev011-review/client-final/.vitest-cache
```

The first 24-test run occurred before adding the 4 independent tests to client-final/independent. Running the unfiltered command now includes both sets (28 total); filter src to reproduce just the author's set.

## Exact build and static serving evidence

Independent build is byte-identical to the author's current dist:

|Artifact|SHA256|Bytes|
|---|---|---|
|assets/index-Cljleezk.js|18961056cbb40370a672dd5d2eecb7eff17eac7777b3af793dc76710373182c9|251775|
|assets/index-BfNXSTnl.css|875891399c65a95d489eecc153a4c8fcc1c5e511f75e2dfff218fc82dc47dc59|13464|
|index.html|2c3ac2f4cd796d81e390f000d6f8bc14ce0fea35454f421caa9c5601d4e77127|477|

`client-build-comparison.json` records the comparison. Offline ASGI serving of these actual rebuilt files returned correct MIME, CSP and no-store, with no token; /v1/topics still required Bearer. Malformed shell newline aliases returned 400 invalid_path. See `built-asgi-verification.json`. No real browser acceptance is claimed by these ASGI tests.

## Wheel verification and coordinator evidence

Independently opened the rebuilt repository wheel and computed SHA256:
`ee9073c2af1374a7543b283a1c65b00b916f83654d81e7fdab5f0d8bd6fe54d5`.
All **35** package source/SQL resources match both current source and the coordinator's installed-resource report, including vector004. No client dist or dotenv file in the wheel. See `wheel-independent-comparison.json`. Reviewer did not reinstall or run package subprocess smoke; those remain coordinator evidence.

Read coordinator artifacts:

- independent-pg.txt: **3 passed in 1.63s**, the independent PG probes executed by main in its own cluster.
- real-http-boundary.json: actual API process rejects newline aliases with 400; ordinary shell 200, business unauthenticated 401, Host/Origin refusals 403.
- Earlier full offline/PG/permission results and updated package report remain separately attributed to main.

The main reports real browser upload/Worker/3 candidates/resolve, a dropped real 202 with one POST plus GET recovery/cancel, and token storage scans passed. At this review point, final saved browser deletion→409 and refreshed-process evidence are still being completed by main; verify their final artifacts rather than treating a progress message as the final artifact.

## Final freeze reconciliation

Before final whole-task signoff, compare the final commit/files with reviewed-source-manifest.json; verify only the authorized integration changes to the test imports/root/status assertion; review the main's post-integration regression and final browser/deletion evidence; record the actual delivery hash. The old a6123e5 baseline is not the reviewed implementation commit. No Git/BM/repository mutations were made by this reviewer.
