# DEV017 independent scoped review — PASS

Goodall / **gpt-6-astra, high** / invocation **01a1aba1-3cb8-7f22-9446-1cf8766ec36f**. Actual model, effort, nickname and parent session were read from this reviewer's own session metadata; see `identity.json`. Parent: `01a0c21b-9bf6-70d3-9896-385321ddb39e`. Review date: 2026-11-05. Baseline: `d9a48c9a009202ef16ef1e62dfbd6d5ff1274714`; reviewed implementation anchor: **656fa5101319b8476d651443c33c53adf951176e**. Runtime/tests remained unchanged during independent verification. Final docs/provenance integration belongs to main.

**No blocking findings. Scope sign-off granted for DEV017's bounded Chinese follow-up retrieval expansion and existing context isolation.** This is not semantic LLM-quality, provider, HTTP/UI, billing, or complete-MVP acceptance.

The actual runtime change is confined to `chat_contracts.py`: ten demonstrative triggers and an explanatory docstring. Existing triggers, normalized 48-character follow-up detection, 160-character previous-question slice and 256-character query cap remain intact. Only the most recent valid user turn enters retrieval; assistant text and explicit memories are not concatenated. q13 now expands to the exact frozen previous question plus `\n追问：` plus the current question; q12 is unchanged. The original normalized question still reaches the SDK.

`GroundedChatService`, `ChatRepository`, the PG harness, search, scenario scorer, and existing invalidation/caller guards are unchanged from the base. The caller still obtains current scoped context, excludes the current response, and passes only that context into `retrieval_query`. PG context remains restricted by owner/topic/conversation, succeeded state, context revision and current snapshot; full audit history is not used as retrieval context. Existing pre-dispatch, resolution and completion checks remain in place. The rule helper itself is not an authorization boundary and requires this caller contract.

The tracked functional delta is the above core change, q13's expected context use changing from false to true, and project version metadata 0.15.0 → 0.15.1. New code/test files are exactly `tests/test_followup_query.py` and `tests/integration/test_followup_context_pg.py`. README, ARCHITECTURE, CHANGELOG and chat-core documentation describe the bounded behavior and unresolved semantic limits. Parsed pyproject and lock data are identical to the base after removing the project version; no dependencies or schemas changed. Detailed base comparisons are in `scope-audit-final.json` and `base-diff-final.txt`.

## Independently executed verification

| Command | Exit | Result |
|---|---:|---|
| `.venv/bin/python -m pytest -p no:cacheprovider tests/test_followup_query.py tests/test_scenario_smoke.py -q -rs` | 0 | 38 passed; 0 skipped |
| `PYTEST_ADDOPTS='-k followup_context' PATH=/opt/homebrew/opt/postgresql@17/bin:$PATH .venv/bin/python scripts/test_pg_queue.py` | 0 | PostgreSQL 17.11, Python 3.11.16; 7 passed, 310 deselected, 0 skipped; normal harness restart check passed |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/followup-context-v1/reviewer/behavior_audit.py` | 0 | Exact old/current q12/q13 comparison, seven invalid inputs rejected, boundaries and explicit false-positive example |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/followup-context-v1/reviewer/audit_scope.py final` | 0 | Scope/version/dependency and historical evidence checks passed |
| `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python evals/followup-context-v1/reviewer/check_main_evidence.py` | 0 | Main BGE report, all 71 input source hashes, frozen data and model assets match |

The first two commands were invoked through `run_review_command.py`, which records exact argv/environment, before/after hashes, timestamps and exit status in `offline-01-command.json` and `pg-01-command.json`; raw logs are adjacent. The PG run used the existing normal isolated harness with escalated local process/socket permission, not an ad hoc cluster. It returned normally after owned cleanup. No BGE repeat, external provider/site call, download, Redis provisioning, DEV015 interruption probe, product/test/doc edit, Git mutation or Basic Memory write was performed by this reviewer.

## Test validity and evidence boundaries

The seven PG cases exercise actual repositories, a real PG index, `SearchService`, `GroundedChatService`, and the Agents SDK. Embedding vectors and SDK HTTP replies are synthetic (`httpx.MockTransport`, model ID `synthetic-deepseek-model`). These tests establish plumbing and isolation, not retrieval relevance or answer semantics.

The search recorder delegates to the real search and asserts the exact owner/topic/query/k tuple. Every `ask` requires succeeded/answered, exactly one new transport invocation, and the original question in the prompt. Thus a canned answer, skipped SDK call, empty evidence path or failed service response cannot independently produce a pass. The q13 case rejects older/assistant/failed-turn antecedents, while confirming the failed user turn survives only in audit history. Owner/topic/conversation cases demonstrate empty target history and then successful local-context expansion, so globally disabling history cannot pass. Forget/correction cases require nonempty context before mutation, unchanged audit history afterward, empty active history, an unexpanded query and correct memory payload. Source deletion similarly keeps audit history and a live survivor index, checks the old cited source, and requires the follow-up to succeed using only surviving evidence. These are meaningful regression controls for the requested invalidation behavior.

All **857 tracked historical evaluation files** were compared byte-for-byte against the base and are unchanged, including all DEV016 reports. Frozen input hashes:

- corpus: `482fb53825bbb584d299e53d69b096e78ac300f0dac1aac91562a15fd7fb4089`
- cases: `bc6e2700e0d9a826ca4d42ffe959459d048004ece786186b6629bf71f3653e9b`

Main's completed `main/scenario-01.json` and `main/pg-and-scenario-01.txt` were independently inspected against those inputs and all 71 hashes in `main/inputs-01.json`. The profile is `bge-m3-5617a9f-onnx-fp32-cpu-v1`; assets SHA256 is `f4579bbdb7975ed00c129827e5c7377d5678b1b088a50c79b14453cb2219de0b`, matching DEV016 and current assets. Main reports exit 0 with normal cleanup; the log shows 313 passed and 4 dedicated-Redis skips, then completed scenario checks. Those four skips are not passes. Main's 85 offline passes and isolated wheel verification are author evidence, not additional reviewer runs.

The real BGE report contains all 16 cases. q12 and q13 both report `previous_context_used=true` with exact expected queries; historical q13 remains false in the preserved old report. The 13 answerable cases have mean source recall@5 and MRR@5 of 1.0. All three unknown cases still receive candidates and unknown-answer quality is `not_evaluated`. `model_approval=false`, `retrieval_quality_approved=false`, and `status_scope=engineering_contracts_only` remain explicit. Simulated text-model output is not presented as real LLM quality. This combination of new product-path PG proof and inspected real-BGE evidence is sufficient for the requested scoped review; no repeat model run was justified.

## Accepted limitations

The substring heuristic cannot disambiguate semantic referents or same-conversation topic switches. For example, after a Redis question, the self-contained question `这份Python教程中的列表如何排序？` still borrows that Redis question; `behavior-audit-01.json` records the actual output. Questions longer than 48 normalized characters are not expanded; only the preceding user question's first 160 characters are available, so a later referent can be lost. These are documented bounded-rule limits, not evidence that arbitrary language resolution or absence of false positives was established. Full semantic fidelity, abstention and injection/conflict reasoning remain outside this sign-off.

`source-manifest-final.json` freezes the reviewed runtime/test/data/metadata hashes and verifies both independent test receipts against final bytes. `artifact-manifest-final.json` lists reviewer artifact hashes. Reviewer writes are frozen after producing these final receipts. Main may complete its task/BM/provenance records; a later runtime or test change requires a new scoped review.
