# DEV025 independent review — 2026-11-06

## Result

The previously reported worker-lifetime P1 is resolved in the hashed snapshot below. No additional actionable finding was identified in the requested source review. This is a scoped offline review, not final end-to-end acceptance. The main owner reported the earlier pre-fix first start stopped normally via stdin `stop` with exit 0; I did not observe it, and the final-source browser/PG business trial is pending.

The original worker caught every exception around the entire poll loop. If a claimed index job lost its lease during `payload` or `publish`, it stopped all further work. The saved probe includes a semantically equivalent reconstruction of that pre-fix loop (formatting condensed) and reproduces the stop using a synthetic `ImportJobError('lease_lost')`. The current loop delegates to `index_one`, which catches only this code around payload/publish. Independent simulated lost-lease cases in each location continued to poll and published a distinct second job without replaying the first. A synthetic uncertain database error and a different `ImportJobError` each stopped the worker and were not retried.

## Independent commands and results

From repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. .venv/bin/python -B evals/first-trial-v1/reviewer-probes.py
shasum -a 256 scripts/chat_fixture.py scripts/trial_support.py apps/client/src/GettingStarted.tsx apps/client/src/getting-started.test.tsx apps/client/src/App.tsx apps/client/src/ChatSettings.tsx apps/client/src/styles.css evals/first-trial-v1/reviewer-probes.py
```

Both exited 0. Probe: original defect reproduced; payload and publish fencing passed; subsequent separate job published and old job was not resubmitted; uncertain RuntimeError and non-lease ImportJobError stopped the worker; synthetic environment settings did not create provider runtime or cache; three exact synthetic URLs accepted, two non-whitelisted URLs rejected without admission; answer quote belonged to input evidence. Expected worker-error status lines in output came from deliberately simulated errors. No PG, browser, listening ports, signals, external network, dependencies, or provider calls were used. The author's reported 16 tests were not independently rerun and are not included in this evidence.

Original review additionally tested the then-current `Settings(_env_file=None)` with synthetic environment values and observed environment key/cache inheritance and provider runtime construction. The subsequent trial-only `TrialSettings` fix was independently checked in this probe; the default fixture remains on `Settings`. Exact synthetic mock transport and source injection were reviewed in source, not as a live end-to-end network interception test. The guide's named views and actions were checked against source. Banner is inserted outside the React root; desktop/mobile rendering, prominence during use, and real source/index/chat lifecycle need the owner's browser/PG trial. No abnormal signal probes were run. Current session exposes no multi-agent dispatch; requested `gpt-6.1-terra high` could not be dispatched or verified, and this reviewer cannot inspect its own model identity.

## SHA-256 reviewed source snapshot

```text
53dd693d35ea6a9ddbf925332ecab3bd95e3d483211f0d90178a34b417ec9be5  scripts/chat_fixture.py
4458401a278a9ceec271acadf43c8a9dec2f9766c37c25cf8ffa055d36cb3441  scripts/trial_support.py
34020dff33e0f2040626d293f19222b88aa70c7cc023338734d44bfb6adebe9e  apps/client/src/GettingStarted.tsx
6a5d9d3ecee848bad4a6e3eb31bf29b3ee0e400083fa0392c417d03376ec51c7  apps/client/src/getting-started.test.tsx
12c9a1a4418e1fbb079227b9150bdfc80f4d47f5b1eb03d198a2b29ffb828de6  apps/client/src/App.tsx
86ca6f01f181a51f50c2fcf3cbce61de4a0acda05760db11a39b0a39d59adef4  apps/client/src/ChatSettings.tsx
f4bacc8361e45a77c6ffa11f14da73efbbcb62a593d77df7dba43938208e11fa  apps/client/src/styles.css
b23ffd52df87fbae2d71ec0d0cc5b6ff66ff7cb52c6616f213c07eca6f6e3be7  evals/first-trial-v1/reviewer-probes.py
```

Shared source may change concurrently; any subsequent edit requires matching the browser evidence and review to the new hashes.

## First-trial document review (follow-up)

Reviewed `docs/FIRST-TRIAL.md` SHA-256 `8b1f2cdecbc91918e4595b4d7564ff26f05fc5541b8b73b32f39cc354c7d4898` against the current launcher, source panels, research path and existing local runbook. The isolated Python dependency imports were independently checked with `.venv/bin/python -I -c 'import vka_api, vka_core, agents; print("PASS isolated Python imports installed application packages and SDK")'` (exit 0); this is not a launch or service test.

Documentation wording finding: line 17 says the top-of-page synthetic banner should always be present. Its injected CSS places it in normal document flow, with no sticky or fixed positioning, so it can scroll out of the viewport. Please clarify that it appears at the top of the page and does not necessarily stay visible while scrolling, unless a persistent visual marker is intended and verified. The instruction to stop normally is consistent with the launcher. Product UI labels and three exact synthetic URLs matched source.

Owner-reported browser progress, not independently witnessed: two synthetic answers with anchored citations passed; a Desktop file selection hung at browser `File.text`, no PG task observed, with unknown submission lock retained and no repeated POST; a separate new-topic temporary-copy file read and upload progressed through source parsing, indexing and dense candidate. Cause of the Desktop read hang is not established. Auto-collection, memory, privacy and final browser verification remained in progress at this review point.

## Final evidence assessment and documentation sign-off

The prior banner wording finding is resolved: `docs/FIRST-TRIAL.md` now explicitly says the banner scrolls with the page; it also correctly labels fixed mock usage/token values. Re-reviewed documentation SHA-256: `75a0e3ac36294a020ff51af28b5356ef1b0872ba0e6bf2ebc53865cb348fdcce`. No remaining actionable documentation finding in the reviewed scope. All seven implementation/frontend hashes above were rechecked and remain unchanged.

I independently inspected the owner's saved browser accessibility snapshots, 390px and desktop screenshots, layout JSON, and `main-final-state.json`; I did not operate the browser, query PG, or witness the steps. The answer/followup snapshots show labelled synthetic excerpts with citations; the upload/resolve snapshots show an indexed source and resolved excerpt; auto-complete/final snapshots show an insufficient-evidence response followed by an available index and explicit manual re-ask notice; context-recheck shows old answers cleared after context change; receipt shows a sealed topic; history snapshot and final state are consistent with preserved seed history. The screenshots show the synthetic banner and first-use guide at the captured top-of-page desktop and 390px views; recorded layout reports width 390 and scroll width 390. These snapshots are point-in-time views, not independent proof of every intermediate mutation, absence of network activity, every viewport, or shutdown.

The owner's final-state JSON reports purged-topic raw count 0, four seed messages, zero runs for the original hung upload, three succeeded queue tasks, two mock calls, worker_failed false, simulated spent 156 microusd and reserved 0. The owner additionally reports memory save/correct/forget, one synthetic fetch and automatic indexing, read-only recovery after reload, and no automatic answer. These are owner-run assertions; point-in-time evidence does not independently demonstrate every transition. Synthetic calls and amounts do not establish real provider behavior or model quality.

The first Desktop-selected file's browser `File.text` was reported pending, with the associated POST timing out and no resubmission; a separate temporary-copy upload completed in another topic. The available information does not establish why the first file read hung or prove that the filesystem caused it. Unknown-result handling remains relevant and 404 does not establish non-submission. The main owner requested normal stop and was still awaiting closed-root proof at review handoff; this review does not claim that final stop or cleanup has been independently verified. The earlier pre-fix normal stop is only owner-reported. No DEV015 abnormal-signal probe was performed.

## Final normal-stop receipt

Subsequently inspected `main-stop.json`: it records normal stdin `stop`, exit 0, both owned roots absent, Ego space 18 finished, and no abnormal-signal exercise. This is the main owner's saved receipt; I did not independently operate or observe the stop or inspect the removed roots. It resolves the previously pending owner-run normal-stop evidence, within that visibility limit.

The final first-trial document SHA-256 remains `75a0e3ac36294a020ff51af28b5356ef1b0872ba0e6bf2ebc53865cb348fdcce`; all seven original reviewed implementation/frontend hashes remain as listed. Owner reports a version-only 0.23.0 runtime/package/lock bump after the trial; current hashes are `ecaf2682d31493a04027de976fcfb53ae7360db1c3fdde027cb342e4d8f870b3` (`apps/api/vka_api/main.py`), `ff2a90c024a986598d64b0121b1475a02151af9c7787a266530be578441460c8` (`pyproject.toml`), and `260ec00c53d3cfb814f19cd9609e988fb05e9a55e8f3577b5c7f9341e1c9e0de` (`uv.lock`). I checked their current version fields, not a full independent diff or rerun after the bump.

The trial's reviewed application path injects MockTransport and a synthetic source override; the owner reports no real provider calls. Neither this evidence nor my review is a global network audit. The original Desktop-selected file read hang remains of unknown cause. No other actionable finding was identified in the scoped review.

## Final release-document follow-up

Re-read `docs/FIRST-TRIAL.md` v1.0.0 and the owner's `main-handoff.md` and `main-package.json`. The document retains the reviewed guidance and explicitly limits the sign-off to synthetic operation. No new actionable finding was identified. SHA-256: FIRST-TRIAL `d4e2501e89bbaaa4f25e685a534451bf125b92649ebb98bb32f4f65e7286dc80`; main-handoff `0dfe2c3912fd643b89b063d7663305557056d0157c3762bd0df874480501280c`; main-package `6adae8f7edaba1b4a97a92d26dec75874dbc3c9c190b24f758e7b337985612ca`. The seven reviewed source hashes and 0.23.0 metadata hashes listed above remain unchanged.

The handoff preserves the original browser file-read uncertainty and separates intermediate screenshots from final states. The package receipt reports wheel SHA-256 `a46d1851c4d818c845a4b68fc287d255cd2c9e78207c2d916cd0ce2cde63ef60` and byte-exact API main, and explicitly states no new clean-install test. I inspected that receipt, not the wheel bytes or an installation. The owner's browser/PG and normal-stop evidence remains owner-observed. The synthetic provider/fetch paths do not constitute a global network audit, and the Desktop file-read root cause remains unknown.
