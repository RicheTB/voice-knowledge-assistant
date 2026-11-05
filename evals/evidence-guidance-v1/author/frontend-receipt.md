# DEV-018 frontend author receipt

Frontend source frozen after the explicitly requested narrow accessibility/copy fix. Implementation evidence only; independent review, main-side browser integration, and final acceptance remain pending.

## Scope

Author: Codex frontend sidecar in the authorized shared checkout. Read AGENTS v0.3.0, CONTRIBUTING v0.6.0, README, ARCHITECTURE v0.15.5-doc, and DEV-018 v0.1.0. User explicitly required direct shared-workspace edits without commits/branch switching, no Python/shared-task/BM edits, and later expanded scope solely to update existing frontend tests for the region label. Actual dispatch invocation/model parameters are not exposed to this sidecar and belong in the coordinator's participation record; none are invented here.

Actual changed frontend paths:

- apps/client/src/chat-contracts.ts
- apps/client/src/ChatResult.tsx
- apps/client/src/ChatPanel.tsx
- apps/client/src/Workspace.tsx
- apps/client/src/evidence-guidance.test.tsx
- apps/client/src/chat.test.tsx

Existing chat.test.tsx changes are only six region-name expectations from “已核验回答” to “回答与证据”. Other live checkout changes belong to other authorized writers and are neither claimed nor hashed here.

Actual evidence paths written by this sidecar:

- evals/evidence-guidance-v1/author/frontend-receipt.md
- evals/evidence-guidance-v1/author/frontend-source-hashes.sha256
- evals/evidence-guidance-v1/author/frontend-build-01.log
- evals/evidence-guidance-v1/author/frontend-build-02.log
- evals/evidence-guidance-v1/author/frontend-build-03.log
- evals/evidence-guidance-v1/author/frontend-checks-00.log
- evals/evidence-guidance-v1/author/frontend-checks-01.log
- evals/evidence-guidance-v1/author/frontend-full-01.log
- evals/evidence-guidance-v1/author/frontend-full-02.log
- evals/evidence-guidance-v1/author/frontend-full-03.log
- evals/evidence-guidance-v1/author/frontend-targeted-01.log
- evals/evidence-guidance-v1/author/frontend-targeted-02.log

## Behavior

- Optional/null evidence_assessment uses exactly outcome/provided_count, the three frozen outcomes, and integer counts 0–5. Checks outcome/status/citation/model/zero-usage consistency. Answered must have citations, refusal must have none, including legacy results. Unique cited chunks cannot exceed provided_count; multiple quotes from one chunk remain valid.
- Missing/null means old classification unknown. No model/usage inference or historical text rewrite. Null model displays “未记录模型”; only explicit no_candidates metadata states no generation call.
- Fixed labels distinguish “未返回片段”, “模型未能据资料作答”, and “引用位置已核验”. Count explanation says actual prompt fragment count, not confidence or all-library matches.
- Region is now “回答与证据”. Answered caveat exactly: “引用与原文一致，不代表答案已被证据充分支持；请对照原文核对。” Refusals say no cited answer formed and offer supplementation/narrowing, without asserting nonexistent citations were checked. Linked accessible description follows the same distinction.
- Refusal guidance asks to narrow the question and state object/time/scope, supplement direct original materials, and wait for indexing before explicitly asking again. Optional onOpenMaterials passes through ChatPanel/ChatConversation to ChatResult; Workspace only changes its existing view to materials on the CURRENT mounted topic.
- Navigation can trigger existing materials GETs, but no POST, automatic search, collection, authorization change, retry, or question resend. Tests cover both topic-a/topic-b, original-key restoration/explicit recovery, and retaining a newer unknown submission's pending lock while viewing an old refusal.
- New refusal test fixtures now use the exact backend INSUFFICIENT_ANSWERS strings read from packages/core/vka_core/chat_contracts.py; absent/null legacy fixtures retain their historical text. Canonicalization/persistence and exact refusal-text enforcement remain backend-owned; frontend does not duplicate canonical text in production validation.

## Exact commands and results

Environment: macOS arm64, Node v24.22.2, npm 11.19.1, existing node_modules. Test/build cwd: /Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client. Each npm process used PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH. Log first lines record exact executable/argv, cwd, timestamps, exit, signal, followed by complete output.

| Exact command | Exit | Result | Evidence |
|---|---|---|---|
| /private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/npm test -- src/evidence-guidance.test.tsx | 0 twice | 49/49 new cases, before final region/copy fix | frontend-targeted-01/02.log |
| /private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/npm test | 0 three times | final: 174/174 tests, 12 files, includes all 49 new cases after final fix | frontend-full-01/02/03.log |
| /private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin/npm run build -- --outDir /private/tmp/vka-dev018-browser-dist | 0 three times | final: tsc --noEmit and Vite build passed after final fix | frontend-build-01/02/03.log |
| git diff --check -- apps/client/src/chat-contracts.ts apps/client/src/ChatResult.tsx apps/client/src/ChatPanel.tsx apps/client/src/Workspace.tsx apps/client/src/evidence-guidance.test.tsx apps/client/src/chat.test.tsx | 0 | tracked own-source whitespace clean; explicit JS whitespace/final-newline checks also include new test | frontend-checks-01.log |
| shasum -a 256 apps/client/src/chat-contracts.ts apps/client/src/ChatResult.tsx apps/client/src/ChatPanel.tsx apps/client/src/Workspace.tsx apps/client/src/evidence-guidance.test.tsx apps/client/src/chat.test.tsx | 0 | only six assigned/expanded-scope frontend sources | frontend-source-hashes.sha256; frontend-checks-01.log |

Final built entry: /private/tmp/vka-dev018-browser-dist/index.html; current JS asset assets/index-QeLk6Idp.js. Vite warned outDir is outside the project and is not emptied; no emptyOutDir override used. Prior generated assets may remain, but index.html references the final asset. Full-suite jsdom performance suggestion is informational.

Failures: no test/typecheck/build failures or skips. One evidence wrapper exited 1 after treating git diff --no-index --check /dev/null apps/client/src/evidence-guidance.test.tsx exit 1 (difference present, no diagnostics) as an error; recorded in frontend-checks-00.log and replaced with explicit checks. Preliminary read-only searches reported the initially nonexistent eval directory and a guessed nonexistent API path; no modifications or validation claims resulted.

## Limits and handoff

Mock fetch/jsdom only on this side. No browser, provider, remote website, model download, install, Python/PG test, backend edit, existing eval edit, shared-task/BM edit, commit, or branch switch. Main owns scratchPG/SDKMock/ego-browser verification and backend canonical refusal history/events validation. These tests do not prove semantic support, real model refusal quality, or final product acceptance.

Source hashes cover only the six frontend files above at freeze. No shared/backend/eval-history hashes. Review/rollback should isolate those frontend diffs and this new test; do not broadly reset or revert other writers' changes or rewrite historical results.
