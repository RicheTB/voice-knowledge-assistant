# DEV-030 Fix1 independent signoff

**PASS for the reviewed DEV-030 normal-stop/resume engineering scope. R1 and R2 are closed for the exact source hashes below; no remaining actionable finding from this targeted review.**

Branch `task/DEV-030-persistent-trial`; reviewed base/HEAD `f763a2c0e77f5f6e6dd6e5cf5c73399e6fdeb3c0` plus uncommitted task changes. Actual reviewer actor/model registration remains with the coordinator. This signoff supersedes the disposition of `reviewer-report.md` for Fix1 only; that initial report and all initial reviewer artifacts remain byte-for-byte unchanged, as verified against `reviewer-artifact-hashes.json`.

## Findings resolved

- **R1 / P1 — ambient libpq configuration:** `scripts/chat_fixture.py:63–67` now removes `PG*` and `VKA_*` from the standalone fixture process before entering either retained workspace or temporary runtime. Independently reran the original persistent-entry counterexample unchanged: passed. Added temporary trial and ordinary fixture entry checks covering synthetic `PGHOSTADDR`, `PGPASSWORD`, `PGSERVICE`, `VKA_TEXT_API_KEY`, and `VKA_DATABASE_URL`: both passed. No connection or credential use was attempted.
- **R2 / P2 — API-thread failure accepted as clean stop:** `scripts/chat_fixture.py:299–307` records exceptions and unrequested return from the retained server wrapper. The pre-command gate at lines 383–385 and post-join gate at lines 459–460 prevent a successful fixture return after those failures. Independently reran the original dead-API-thread counterexample unchanged: passed. Added tests that invoke the actual new `RetainedServer.run()` wrapper synchronously around a fake base server. Unexpected return, exception before stop, exception after coordinated stop, and unexpected return during Worker join all propagate `trial_api_failed_workspace_preserved`; normal coordinated shutdown succeeds. No actual threads, sockets, PG, signals, or provider calls are involved.

The exception-after-stop case specifically verifies that setting `api_stop_requested` does not mask a subsequently raised exception. The Worker-join case exercises the interval after stdin stop acceptance but before the API shutdown request. These are deterministic control-flow tests, not claims of exhaustive operating-system scheduling coverage.

## Exact results

| Independent Fix1 run | Result |
|---|---|
| Two original counterexamples, original test file unchanged | 2 passed in 1.00s |
| Five actual wrapper outcome cases plus two temporary entry cases | 7 passed in 0.75s |
| Total new independent Fix1 executions | **9 passed, 0 failed** |

Exact commands, return codes, and outputs: `reviewer-fix1-test-results.json`; raw logs: `reviewer-fix1-exact-counterexamples.log` and `reviewer-fix1-wrapper-probes.log`; new test source: `reviewer-fix1-probes.py`. No broad suite was rerun by this reviewer after Fix1. The coordinator separately reports its 70 existing tests plus the original six reviewer cases, **76 passed**; those are not counted as this reviewer's executions. The initial review's 70 passing tests and its original failures remain separately recorded.

## Actual normal two-launch evidence

Independently read `main-normal-reopen-fix1.json`, the corresponding probe source, and permitted state/metadata in `/private/tmp/vka-dev030-tclsew7g/workspace`. Did not execute the probe, query the database, contact the API, or inspect/operate a running service.

The coordinator's report and explicit `before == after` assertion support equality of all nine retained fields: topics, sources, history, memories, answer, upload, policy, operations, and facts. Both normal stops returned 0; mock call counts are 1 then 0; the settled amount 78 and unknown reservation 9 remain unchanged; token rotation and rejection of the old token with HTTP 401 were asserted by the coordinator. Runtime hashes match the exact Fix1 source independently tested here.

Independent filesystem checks found the marked root owned by the current user, mode 0700; `trial.json`, `control.json`, `api-token`, and `lifecycle.lock` mode 0600; state `stopped`; no `postmaster.pid`; matching bound script and PG configuration hashes; and matching current control/api-token values by hash only. No plaintext token was emitted or recorded. Pidfile absence is a filesystem observation, not an independent process inspection. Detailed results: `reviewer-fix1-evidence.json`.

The prior two roots and pre-fix normal-run records remain historical evidence. Their fixture binding intentionally differs from Fix1, so they must not be edited to force resume. No old root was started or modified by this reviewer.

## Packaging and retained failures

Read `main-package.json` and `main-package-failure.json`. Independently verified the final wheel's SHA-256 and that its `vka_api/main.py` bytes equal the current repository file, without extracting, installing, rebuilding, or changing dependencies:

`/private/tmp/vka-dev030-dist/voice_knowledge_assistant-0.28.0-py3-none-any.whl`

SHA-256: `c2104e486dbe26d0cd947cb571fc83885bb93847d97b3b76eefccd95121899a9`.

The default `uv build --offline` sdist failure caused by historical untracked pytest symlinks is retained as a packaging attempt failure; the record says it produced no wheel and only its own failed tar artifact was removed. The subsequent explicit offline wheel build is coordinator-run evidence. Repository launcher/helper scripts are not wheel payload. The coordinator's initial Fix1 Ruff format failure (missing blank before the class) also remains in `main-fix1.json`; this review used the final formatted hash. That file's `actual_fix1_not_yet_run` describes its earlier stage and is superseded for runtime evidence by `main-normal-reopen-fix1.json`.

All original author/main/reviewer failures, including the incorrect synthetic snapshot admission probe, remain in their original reports. No failure was converted into a pass retroactively.

## Exact reviewed source and acceptance boundary

Only `scripts/chat_fixture.py` changed among the implementation, version, launcher, and test inputs from the initial independent review. All other reviewed code hashes remained equal; none drifted during or after these Fix1 checks. Full manifest: `reviewer-fix1-input-hashes.json`.

| File | SHA-256 |
|---|---|
| `scripts/chat_fixture.py` | `3bb148506b9a1899e47a7b82ccfae03c1bca361af6ab08caea9ed209b5460c5d` |
| `scripts/trial_workspace.py` | `d5252104cb74012178eaad080f2d5c546a92ec4f1fe2cdb61017e31476224195` |
| `scripts/try_mvp.py` | `d20433512d416466dc8a81251f93f591656f1f3df175a7d7e230510fb051e614` |
| `scripts/trial_support.py` | `579867046895aa93d14963dc5ed759dcba0cd975988edd71e3f3713e924c3899` |
| `scripts/local_mvp.py` (unchanged) | `6c991311e79e56f150e3a9ca6e4609a9b67bfe05260e9c9255a8f8e3f9f627ff` |
| `打开保留模拟试用.command` | `df117af8d1a9ac7653671007204dff79e260161d1231c7cfe29ecf5bc5b3fe86` |
| `tests/test_trial_workspace.py` | `65cabbde57d5393ed8cefc010dc79fffd126b538b5682598917c8a57ee05e729` |
| `tests/test_persistent_trial_entry.py` | `70bc34f6ece2c5550b80f72defe585c4975f9e230ae4b8201223d4bd3383f0b5` |

This approves DEV-030's scoped synthetic persistence and normal stop/resume behavior for these inputs. It does not extend to abnormal PG/signal recovery, real provider/model quality, a fresh-install claim, or final user MVP acceptance. The reviewer wrote only `evals/persistent-trial-v1/reviewer-*`; no product/shared-doc/Git/BM change or prohibited test was made.
