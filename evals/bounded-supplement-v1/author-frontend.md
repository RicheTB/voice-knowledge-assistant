# DEV019 frontend author evidence

Date: 2026-11-05 (Asia/Shanghai). Shared checkout: `/Users/zyb/Desktop/mcp/voice-knowledge-assistant`, branch `task/DEV-019-bounded-supplement`. Read `AGENTS.md`, `CONTRIBUTING.md`, `docs/tasks/DEV-019.md` frozen contract, `README.md`, and `ARCHITECTURE.md` before implementation. This is the frontend author's implementation/test receipt; main author owns integration, shared docs and independent review.

## Actual owned file list

- `apps/client/src/source-contracts.ts`
- `apps/client/src/SourcePanel.tsx`
- `apps/client/src/Workspace.tsx`
- `apps/client/src/ChatPanel.tsx`
- `apps/client/src/ChatResult.tsx`
- `apps/client/src/supplement.test.tsx` (new)
- `evals/bounded-supplement-v1/author-frontend.md` (new; this evidence)

No author edits to Python, migrations, task tickets, Basic Memory, package manifests/lockfiles, or shared docs. Other authors' concurrent checkout changes are retained. No commits, pushes, other agents, dependency installation, real websites, search/model providers, or network use by this author. Build produced ignored `apps/client/dist` assets through the required existing build script; these are not source changes.

## Implemented behavior

`SourcePanel` has a question-driven supplement mode alongside the existing upload and specified-URL collection modes. Workspace exposes “问题补采” without requiring any chat response. A refusal's optional callback explicitly navigates to supplementation and prefills the saved response's question, including in the second topic; it never derives the question from an unsent editor draft or submits anything. Chat recovery keys remain intact. Callbacks remain optional for standalone panels/results.

Inputs are question, an explicitly chosen gap kind, 1–5 distinct canonical HTTPS URLs, request cap 1–20 (at least URL count), and total runtime 30–600 seconds. Budgets start blank and never increase as URLs change. The only POST body fields are `key`, `question`, `gap_kind`, `urls`, `request_limit`, `run_seconds`. All C0/C1 controls, including leading/trailing newline or tab, are rejected before whitespace trimming. Unicode point count and UTF-8 byte bounds are checked; no Unicode normalization or hidden BOM removal. URL normalization preserves the chosen path/dot segments and query instead of introducing browser path rewriting or search parameters. The server owns generation of stable `web-<64hex>` source IDs; supplementary receipts validate their shape.

The mode uses the same collection-policy GET/save UI and exact-host/live-TTL checks. Valid existing grants are reused without per-question consent or automatic extension. Source identity, pending locks, unknown submissions, by-key recovery, by-ID polling and cancellation all use the existing `Api.collectionKeys` / collection-task map and existing `SourceSession` handlers. `api.ts` is unchanged. No separate supplement queue/identity map, polling loop, or recovery endpoints were introduced.

The ordinary receipt shape and historical responses remain unmodified. Optional `supplement` metadata accepts absent/null, or an exact validated four-field object; malformed/extra metadata fails closed. New `no_new_information` and childless `index_stale` require nonnull supplementary metadata, `state=succeeded`, `index=null`, and `error_code=null`. Request counts and source counts must respect the supplement cap. Submission replies also require matching metadata and URL/source count. Unknown or malformed writes keep the original key locked and do not retry POST.

“No new information” is presented as exact same-URL normalized-text-version comparison, with no duplicate index build, no claim of semantic knowledge gain/lack of gain, and no claim the question was answered. Collection/index queued, failed, cancelled and stale do not offer a completion action. Only a current completed child index offers explicit return to chat for a manual question; no automatic collection, search, model call or charged chat retry. Completion notification retains the existing complete-only behavior.

## Executed environment and commands

All npm commands ran in `/Users/zyb/Desktop/mcp/voice-knowledge-assistant/apps/client`, with the existing installed dependencies and:

```sh
export PATH=/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin:$PATH
node --version
# v24.22.2; exit 0
npm --version
# 11.19.1; exit 0
npm run typecheck
# tsc --noEmit; exit 0
npm test
# vitest run; exit 0
npm run build
# npm run typecheck && vite build; exit 0
```

Final full test result (21:36:00 local start): **13 test files passed, 241 tests passed**, duration 4.76 seconds. New supplement test file has 67 cases including generated parameterized cases. All preexisting tests were preserved. Test transport is mocked using existing `installFetch`/`chatFetch`; unexpected requests fail rather than reaching real endpoints.

Raw final summaries:

```text
Test Files  13 passed (13)
     Tests  241 passed (241)
  Start at  21:36:00
  Duration  4.76s (environment 46%, tests 44%, setup 6%, transform 3%, import 1%)

vite v8.3.5 building client environment for production...
✓ 34 modules transformed.
dist/index.html                   0.47 kB │ gzip:   0.33 kB
dist/assets/index-BREMtj6d.css   16.49 kB │ gzip:   4.45 kB
dist/assets/index-CLBXZAZd.js   322.22 kB │ gzip: 100.94 kB
✓ built in 449ms
```

Full local temporary logs (not tracked): `/private/tmp/vka-dev019-frontend-test.log` and `/private/tmp/vka-dev019-frontend-build.log`. Runs used `set -o pipefail` with `tee`, and both commands returned exit 0. Vitest additionally printed an informational jsdom environment timing suggestion; no test failure/build warning.

Also executed from repository root:

```sh
git diff --check -- apps/client/src
# exit 0, no output
shasum -a 256 apps/client/dist/index.html apps/client/dist/assets/*
# exit 0; hashes below
```

Build readiness: local dist is ready for main author's fixture/browser review. This author did not create or overwrite `/private/tmp/vka-dev019-browser-dist`.

| Built file | SHA-256 |
| --- | --- |
| `apps/client/dist/index.html` | `e66e8dec6d47078a7219a3a38c972f43a7f8a20f7cd37f1c4f92095527a9e9b4` |
| `apps/client/dist/assets/index-BREMtj6d.css` | `2f1bec3890e643923094a753f3d6a45116af9af56caf1b57048658142d16a9b4` |
| `apps/client/dist/assets/index-CLBXZAZd.js` | `7d6a68ed970247a2376ff4686d9a3d356939c853fc10cf973c34c985496e74b4` |

## Meaningful coverage and intermediate outcomes

Coverage includes absent/null historical metadata without mutation; strict metadata keys/types/gap kinds/numeric bounds; all C0/C1 controls before trimming; 2000 astral Unicode characters; whitespace trim preserving BOM/decomposed spelling; canonical duplicate URL rejection, invalid targets and 1–5 URL counts; exact six-field POST and explicit unchanged quotas; existing live policy, expiry, revocation, malformed policy, subdomain denial; malformed/mismatched initial receipts retaining locks; childless unchanged/stale outcomes stopping without claiming index/answer completion; serial polling until current child-index completion; completion callback only after index publication; unknown POST across ordinary-panel remount with 404 retaining its lock and original-key GET recovery; true/false/unknown cancellation retaining query-only state and rejecting a wrong historical UUID until the matching terminal; aborted/late responses across topic switches; current-topic refusal prefill and chat key preservation; independent workspace navigation; ordinary/supplement shared pending locks; and no automatic POST or charged retry from navigation/completion.

Earlier actual runs, before final verification:

- `npm run typecheck`: exit 0; `npm test -- src/source.test.tsx src/evidence-guidance.test.tsx`: exit 0, 2 files / 92 tests passed.
- An initial test-file creation command used a repository-relative output path while the command cwd was already `apps/client`; shell returned `no such file or directory`, then `npm test -- src/supplement.test.tsx` returned exit 1 (`No test files found`). Corrected the output path to `src/supplement.test.tsx`; no out-of-scope file was created.
- First actual targeted supplement run: typecheck exit 0; targeted test exit 1, **65 passed / 1 failed**. Failure: `Unable to find an accessible element with the role "button" and name "提交本轮问题补采"`. The test's second click searched for the pre-request label after the existing busy state renamed it to “请求处理中…”. Changed that duplicate-submission assertion to submit the same form while busy, which also exercises the handler guard directly.
- Targeted rerun: `npm test -- src/supplement.test.tsx`, exit 0, **66 passed**, 1 file, 1.28 seconds. Added the final exhaustive control/whitespace regression case afterward; the final full typecheck/test/build above include it.

## Limits / handoff

This receipt establishes author-side mocked UI/contract behavior and successful local compilation/build. Real browser checks, core/HTTP/PG integration and independent review belong to the main/reviewer workflow. No claim of real-site behavior, semantic answer quality, complete research budgeting or MVP acceptance. Leaving the panel stops local requests/polling but does not cancel server work; copied collection keys recover via existing collection endpoints. Scope and authorization changes remain enforced by backend on every request.
