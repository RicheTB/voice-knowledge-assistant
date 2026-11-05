# DEV-030 independent review — changes requested

Reviewed branch `task/DEV-030-persistent-trial`, HEAD/base `f763a2c0e77f5f6e6dd6e5cf5c73399e6fdeb3c0`, including the uncommitted implementation. Reviewer identity/model registration remains with the coordinator. This review did not change product code, shared documentation, Git state, Basic Memory, dependencies, or services.

**Disposition: two actionable defects remain (P1 and P2). Normal two-launch evidence is accepted as coordinator-run evidence, but final signoff is withheld for the reviewed hashes.**

## Findings

### R1 — P1: preserve the standalone operator's libpq environment isolation

Location: `scripts/chat_fixture.py:74–87`, especially entry into `retained.workspace()` at line 81; `scripts/trial_workspace.py:189–195` consumes the imported helper.

The persistent entry imports `local_mvp.py` and calls its database helper without invoking its `main()`. The original operator explicitly removes `PG*` and `VKA_*` environment variables at `scripts/local_mvp.py:1325–1328`; neither the new entry nor the workspace context performs that step. `TrialSettings` suppresses Pydantic configuration sources only, and `local.clean_env()` is applied only to subprocesses. Python `psycopg.connect()` calls still inherit ambient libpq parameters and credentials.

Concrete trigger: launch the retained entry from a shell with `PGHOSTADDR` and/or `PGPASSWORD`/`PGSERVICE` set. The independent entry-point stub shows the synthetic `PGHOSTADDR` and `PGPASSWORD` sentinels still present at workspace entry. This violates the explicit no-environment-credentials contract; an ambient host address can also redirect libpq away from the owned Unix socket. The creation path uses `verify=False` for the first database context and then performs migrations, so subprocess configuration/identity checks alone do not establish the identity of Python's connection. No redirected connection, credential authentication, or real network operation was attempted by the reviewer.

Fix the standalone trial process's environment before any Python database connection, preserving the immutable helper. Cover both retained entry and any alternate route to the same runtime. The original temporary path already shared the ambient-libpq weakness; adding retained workspaces does not inherit the original standalone operator's sanitizer automatically.

Evidence: `reviewer-probes.py::test_persistent_main_strips_libpq_environment_before_workspace`; `reviewer-env-diagnostic.log`. This test stops at a fake workspace boundary and never enters the PG helper.

### R2 — P2: propagate API-thread failure before granting a clean restart

Location: `scripts/chat_fixture.py:418–438` (clean-stop decision and thread join); consequence at `scripts/trial_workspace.py:203–207`.

The clean-stop decision checks stdin `stop` and `worker_failed`, but has no API-thread outcome. After `server.started` becomes true, a server-thread exception or premature return is not propagated. A later `stop` passes the gate; `join()` followed by `is_alive() == False` is treated as successful shutdown. The outer workspace context can then write `state="stopped"`, permitting automatic resume after an application failure despite the task's clean-exit-only contract.

Independent synchronous thread stubs reproduce this with `server.started=True` and an already-dead API thread: `run()` returns successfully instead of rejecting the stop. This is not a signal-injection or real-thread test. Capture/propagate server failure or unexpected termination and require positive normal-shutdown evidence; a dead thread alone is insufficient. Preserve the non-resumable state on failure, including errors during shutdown.

Evidence: `reviewer-probes.py::test_api_thread_failure_must_not_count_as_clean_stop`; `reviewer-probes-final.log`.

## Verification and boundaries

- Existing selected offline suites: **70 passed**, 1.48 seconds (`test_trial_workspace`, `test_persistent_trial_entry`, `test_trial_launcher`, `test_trial_preflight`, `test_trial_support`).
- Final independent fixture/entry probes: **4 passed, 2 failed**, 1.27 seconds. Passing cases cover resume with all seed/migrate/billing mutation methods forbidden, mock transport and explicit synthetic key wiring, no cleanup of retained root, token-free stdout, and propagation of EOF, worker failure, and startup failure. The two failures correspond to R1/R2.
- A focused rerun of R1 after improving assertion diagnostics: **1 failed**, 1.11 seconds, same defect. This is not an additional distinct case.
- Ruff check and format check passed for the six implementation/test Python files under review.
- Distinct final cases: **76 total, 74 passed, 2 failed**; repeated runs are not added to the total. Exact command arrays, exit codes and outputs are in `reviewer-test-results.json`.

No PG/initdb/service, network, model, dependency-installation, or signal test was run. `tests/test_local_mvp.py` and DEV015 denied probes were not run, renamed, or delegated. Existing lifecycle tests use guarded database stubs; the new probes use fake listeners, fake server/threads, fake repositories and a fake workspace boundary. The shell-wrapper suite runs only its synthetic executable. Python bytecode and pytest cache writes were disabled. Product/source hashes matched the supplied initial receipt, including the `control_state = {}` defensive change.

Static review confirms create-only seed/migrate branching, no resume-time refund/regrant/reseed code, fixed synthetic source fetch and MockTransport wiring, per-start API token replacement, refusal of non-stopped states/version or web drift, private paths and runtime files, and exclusive locking. The unmodified database helper checks configuration files and endpoint settings, pre-start system identity on resume and post-start identity, and shutdown before the state becomes stopped. Those checks do not compensate for R1. Temporary argv and banner compatibility passed the existing offline suites; no live temporary service was launched.

## Coordinator's actual normal two-run evidence — inspected, not re-executed

Read `main-normal-reopen-fixed.json`, its executable probe source, the archived initial report/probe, and permitted filesystem metadata/private state in the two supplied marked roots. Did not query their databases or contact their API. No token plaintext was emitted or saved; current control-token and api-token values were compared by hash in memory only.

The final report and its source assertions support two exit-code-0 stops; equal pre/post topics, sources, history, memories, answer/upload receipts, model policy, operation state and facts; one settled plus one unknown operation; identical ledgers (spent 78, reserved 9); mock call count 1 then 0; new token and old-token HTTP 401. These are coordinator-executed assertions, not an independent replay or inference from row counts alone. The probe compares complete `before == after` objects and canonical fact hashes. Runtime hashes in the report match this review.

Both `/private/tmp/vka-dev030-ox4_pxjx/workspace` and `/private/tmp/vka-dev030-fgj1slpx/workspace` have state `stopped`, owned 0700 roots, 0600 runtime files, no `postmaster.pid`, matching bound script/configuration hashes, and matching current token-file hashes. Absence of a pidfile is a filesystem observation, not an independent process/service inspection. Detailed read-only results and evidence hashes: `reviewer-main-evidence.json`.

This successful normal path does not exercise either R1 or R2. It does not establish final acceptance for their exceptional/environmental cases.

## Original failures retained

1. Author: two initial Ruff E501 checks, then corrected literals; retained in `author-receipt.md`.
2. Main: initial programmatic indentation selected the wrong block, failing syntax/long-line checks before execution; retained in `main-initial.json`.
3. Main: first state suite had **69 passed / 1 failed**, helper positional `root` collided with a keyword; corrected before **70 passed**. Initial receipt preserved.
4. Main actual probe: `snapshot=None` despite an active index caused `BillingError(snapshot_changed)` before the synthetic unknown operation was admitted. Normal cleanup exit 0 and the stopped initial root were preserved. Corrected probe uses the completed answer's snapshot, with a fresh root. Archived `main-normal-reopen-initial.*` retained; this is a probe defect, not a product finding.
5. Reviewer: first five new probes all failed because the fake DSN `synthetic-dsn` did not satisfy real Settings parsing. Corrected to a syntactically valid nonexistent Unix-socket DSN while all connections remained forbidden. `reviewer-probes-initial.log` and its result record remain. Corrected run was **4 passed / 1 failed**; adding the independent environment case produced **4 passed / 2 failed**. Environment-mapping representations were removed from one failure log without removing the failure, and the focused safe diagnostic was rerun.
6. Reviewer read-only discovery command referenced nonexistent `apps/api/vka_api/chat.py`, exit 2; subsequent reads used the actual app wiring. No test/service executed in that command.

## Exact reviewed inputs

`reviewer-input-hashes.json` records all reviewed implementation/test files, the immutable helper, version files, required documentation and original receipts. `reviewer-final-input-hashes.json` confirms that those inputs were unchanged at the end of the offline test sequence. Later coordinator documentation edits are outside that frozen snapshot. The table below is generated from the original review manifest.

| File | SHA-256 |
|---|---|
| `scripts/trial_workspace.py` | `d5252104cb74012178eaad080f2d5c546a92ec4f1fe2cdb61017e31476224195` |
| `scripts/chat_fixture.py` | `ace51f69895486516ba3509b8ec315933db240f5bc8f936f07a6f5186f6a5ff8` |
| `scripts/try_mvp.py` | `d20433512d416466dc8a81251f93f591656f1f3df175a7d7e230510fb051e614` |
| `scripts/trial_support.py` | `579867046895aa93d14963dc5ed759dcba0cd975988edd71e3f3713e924c3899` |
| `tests/test_trial_workspace.py` | `65cabbde57d5393ed8cefc010dc79fffd126b538b5682598917c8a57ee05e729` |
| `tests/test_persistent_trial_entry.py` | `70bc34f6ece2c5550b80f72defe585c4975f9e230ae4b8201223d4bd3383f0b5` |
| `打开保留模拟试用.command` | `df117af8d1a9ac7653671007204dff79e260161d1231c7cfe29ecf5bc5b3fe86` |
| `scripts/local_mvp.py` (unchanged helper) | `6c991311e79e56f150e3a9ca6e4609a9b67bfe05260e9c9255a8f8e3f9f627ff` |
