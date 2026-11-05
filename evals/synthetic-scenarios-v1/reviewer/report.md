# DEV016 independent review — final scoped PASS

Reviewer Codex `01a1ab8a-d06f-7752-8f38-86601c0912c8`; dispatched model `gpt-6-astra`, reasoning `high`, verified from parent spawnAgent record `exec-9169c11f-e8ad-4704-8730-421726a6fb4c`. Repository `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`, branch `task/DEV-016-synthetic-scenarios`, baseline `ab010d3ad68f9ddd9f65c1cfe1034d43213613a2`. Reviewed implementation commit after final run: `4f0a0c0b20df36acbd55fc292384607d538581d3`. Main committed during the run; source hashes demonstrate executable inputs did not change.

**PASS only for the independently covered synthetic evaluator, scoring/provenance, and exercised PG/core/SDK contracts. Both P2 findings below are resolved. No outstanding blocker within this scope.** This is not full MVP, real semantic-answer, temporal/conflict-reasoning, prompt-injection resistance, production-security, model-selection, real-provider/billing, HTTP/UI, or DEV015 acceptance. Existing no-answer baseline **FAIL remains**.

## Findings and resolutions

1. **P2: q13 silently loses its prior referent.** Original `scripts/scenario_smoke.py:351–357` passed previous-question history to the existing product heuristic, but q13's “那这份电子副本…” triggers none of its referential keywords. q12 used previous context; q13 searched only the current turn. Independent `offline-02.txt` and `audit-01.txt` reproduce this on original source. Fixed in evaluator `query_context` (current lines 131–141) and report construction (401–409), with q12/q13 regression tests: report the original previous question, whether it changes the query, and `previous_question_not_used`. Frozen inputs/product were not altered. Final run confirms q12=true and q13=false. This resolves reporting honesty, not the underlying product heuristic limitation.
2. **P2: deletion test could pass for unrelated failures.** Original `scripts/scenario_smoke.py:320–324` accepted any failed/no-result response. `audit-01.txt` reproduces false acceptance of `invalid_model_answer`, `retrieval_unavailable`, and `provider_outcome_unknown`. Main added exact `evidence_changed`, two fixture calls (saved success + deletion), one completed deletion callback, and saved-key redelivery rejection with no extra call (current lines 144–151 and 334–374). Final real run records the exact observation and both saved-response checks. Independent final negative matrix verifies 288 combinations. This was an evaluator assertion gap, not a demonstrated product fencing defect.

Original pre-fix `run-01.json/.txt`, command/source manifests, and audits remain unchanged. No failed reviewer model run occurred; main's original failures remain main-owned and were not modified.

## Reproduced evidence

| Evidence | Actual outcome | Scope |
|---|---|---|
| `offline-01.txt` | 82 passed, 1.65 s, exit 0 | Initial scenario + existing grounded-chat/retrieval offline tests |
| `offline-02.txt` | 16 query calls invariant to changed id/category/note/relevance/gold; 9,840 scoring combinations pass | Independently authored mocked orchestration and scoring oracle |
| `run-01.json/.txt` | exit 0; 58.134 s scenario wall; 14 checks, 8 mock calls | Pre-fix real local BGE/PG/core/SDK contracts |
| `audit-01.txt` | 80 evidence rows, 19 literal quotes and arithmetic verified; both findings reproduced | Independent pre-fix raw report audit |
| `offline-03.txt` | 22 passed, 1.28 s, exit 0 | Revised scenario tests |
| `offline-04.txt` | Same independent label-mutation and 9,840-combination oracle pass | Revised orchestration |
| `lint-01.txt` | Ruff check and format check pass | Three changed implementation/test files |
| `run-02.json/.txt` | exit 0; 62.166 s scenario wall; 16 checks, 9 mock calls | Final independent real local BGE/PG/core/SDK contracts |
| `audit-02.txt` | 80 evidence rows, 19 quotes, arithmetic, context flags, exact deletion observations, 288 negative combinations pass | Final independent audit |

Every row has adjacent `*-command.json` with exact argv or shell command, environment overrides and exit code. Inline independent probes are preserved verbatim in command JSON. Mock-only tests are not model success. Initial existing offline tests included coroutine-cancellation mocks; no real-process signal/interruption probes or DEV015 work occurred.

Final real command (fresh output names, explicitly authorized after main released model resources):

```sh
PYTHONDONTWRITEBYTECODE=1 PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py --import-smoke-only --scenario-report evals/synthetic-scenarios-v1/reviewer/run-02.json --model-root models/bge-m3-5617a9f --assets evals/bge-m3-cpu-v1/assets.json > evals/synthetic-scenarios-v1/reviewer/run-02.txt 2>&1
```

The unchanged owned-cluster harness creates private PG17 Unix-socket storage, performs its normal two restarts, and completes normal stop/cleanup before exit 0. No existing service was manipulated. No network/provider/site/download activity was introduced. Sandbox escalation was only for this authorized ordinary harness lifecycle.

## Final results and gates

- 8 frozen fictional sources, 16 cases, 13 answerable: source Recall@5 = 1.0, MRR@5 = 1.0, complete source coverage 13/13; all 19 gold quotes found. Conflict and temporal cases include both necessary sources. Tiny synthetic top-five-of-eight coverage is descriptive, not a quality approval.
- Unknown questions: 3/3 returned five candidates; excluded from answerable metrics. Candidate presence is not an answer or abstention success; unknown answer quality is `not_evaluated`.
- Gold is read for validation/scoring only. Import sends source ID/body; retrieval sees question plus the product-selected prior user question; transport sees prompt evidence/history/explicit memories. The independently mutated labels changed scores but not search calls. Fixture chooses actual prompt evidence mechanically, not gold or case ID.
- Final 16 core engineering checks cover persistence/reopen, idempotency, history and explicit-memory behavior, citation failures, simulated insufficient response, exact deletion and saved-result redelivery rejection. Simulated semantic mismatch still **succeeds**, explicitly demonstrating that a valid quote does not establish entailment. No actual generated-answer correctness or injection resistance is asserted.
- 9 local MockTransport calls, each synthetic 100 input / 40 output tokens; real-provider calls 0. This usage is fabricated fixture accounting, not costs or real inference quality. BGE retrieval is real, dense, cache off.
- BGE-M3 revision `5617a9f61b028005a4858fdac845db406aefb181`, profile `bge-m3-5617a9f-onnx-fp32-cpu-v1`, ONNX FP32 CPU. Existing encoding child verifies the pinned manifest and all local asset bytes before model loading. Final scenario wall 62.166 s; worker 4.658 s, sampled worker-tree peak 1,778,991,104 bytes / 36 samples. Not whole-run peak RSS or a benchmark.
- Evidence provenance is sufficient for this reproduction: corpus/cases raw SHA, per-chunk source-version SHA/offsets/text, exact model manifest/revision, executable source/test/lockfile hashes, commands and raw outputs. Every returned chunk was independently matched to its source substring and source hash. Source manifests record pre/post identities; all runtime/test/input identities stayed unchanged during each run. This is not a security attestation or arbitrary-source provenance guarantee.

## Exact final identities

| Path | SHA256 |
|---|---|
| `scripts/scenario_smoke.py` | `34838c67623e9a03f6624c53405838d49a4eef6f08df77808fcfdf6b48ffafc8` |
| `scripts/test_pg_queue.py` | `b8a84c26949258b7cabee5952e1e43f9783611aaa9057b94f4a62617abdcdff3` |
| `tests/test_scenario_smoke.py` | `8673ad166d2f54279b8083d93a79e0e0b3b0dc7c470885997e5e3052c6afa64f` |
| `evals/synthetic-scenarios-v1/corpus.json` | `482fb53825bbb584d299e53d69b096e78ac300f0dac1aac91562a15fd7fb4089` |
| `evals/synthetic-scenarios-v1/cases.json` | `bc6e2700e0d9a826ca4d42ffe959459d048004ece786186b6629bf71f3653e9b` |
| `evals/bge-m3-cpu-v1/assets.json` | `f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b` |

Full source identities/dependency versions: initial `source-manifest-before.json`; pre-fix post-run `source-manifest-after-run-01.json`; revised pre-run `source-manifest-before-run-02.json`; final `source-manifest-final.json`. Final canonical runtime/test/input manifest SHA256: `5b0c8db24fd528c2ce457cfbe3029f9a7403e08d0675818a51c7bc56a409b9ab` (sorted compact JSON mapping). SQL migrations were initially captured post-run-01, verified unchanged from baseline, and captured before run-02.

## Ownership and freeze

Reviewer wrote only `evals/synthetic-scenarios-v1/reviewer/`: this report, raw run/offline/audit/lint outputs, exact command JSON, source manifests and final evidence manifest. Main owns the changes to `scripts/scenario_smoke.py`, `scripts/test_pg_queue.py`, `tests/test_scenario_smoke.py`, README/CHANGELOG/task documentation; Singer owns the frozen dataset files. Reviewer made no product/docs/runner, Git, Basic Memory or external-service writes.

Owned generated `pytest-tmp-01` and `pytest-tmp-03` were removed after testing. No generated directories or temporary duplicate fixtures remain under reviewer. All remaining files are deliberate evidence; `evidence-manifest-final.json` inventories their paths, sizes and SHA256 (excluding itself). **Reviewer write scope is now frozen; no model process/session remains running from reviewer commands, and no further runs or writes are planned.** Final receipt goes to main for its task/docs/BM updates and evidence commit. App thread messaging to the native parent was unavailable; findings were shared through this report and normal task updates.
