# DEV-023 frontend author receipt

2026-11-06 Asia/Shanghai. Assignment: frontend author, model `gpt-6.1-sol`, effort `high` (supplied by dispatch). Base/observed HEAD `6bbe36bfb14717f48482de4e855fb8bd0b696b42`; existing branch `task/DEV-023-bounded-research`. Read AGENTS v0.3.0, CONTRIBUTING v0.6.0, README, ARCHITECTURE and frozen docs/tasks/DEV-023.md v0.1.0 before implementation. No branch creation, dependency installation or commit.

Implemented directly against the frozen contract; no infeasible contract or transport blocker found. Existing `Api.request` already accepts a method string and safely handles PUT, so neither api.ts nor ui.tsx needed changes. The coordinator's concurrently authored research service canonicalizes/sorts the URL collection; acknowledgement validation compares exact URL sets without accepting additional/replaced URLs or relying on order.

Owned changes only:

- New `apps/client/src/ResearchPanel.tsx`: policy configuration, explicit grant/disable, numeric/host checks, replacement preview, current allocated request reservations, recent 20 decisions with bounded-history notice, manual refresh and exact linked cancellation. Also exports `ResearchOutcome` for saved chat response progress, stop reasons, original-response GET and optional navigation to policy.
- New `apps/client/src/research-contracts.ts`: exact strict policy/input/run/list/outcome validators; reuse `isCollectionJob` including supplemental/index states; UUID/timestamp/order/identity checks; API-object/topic memory isolation and unknown-operation locks.
- New `apps/client/src/research.test.tsx`: 102 synthetic cases.
- Minimal `Workspace.tsx`, `ChatPanel.tsx` and `styles.css` wiring/styling.
- This receipt and `author-frontend.log`.

Core/API, source-contracts, api.ts/ui.tsx, task/shared documentation and other authors' files were not modified. Repository status contains concurrent coordinator changes outside this scope; they are not this author's work.

Behavior and recovery:

- The browser never starts research itself. Mount/refresh use the exact GET routes without query/body. Saved chat responses query `/v1/topics/{topic}/responses/{response_id}/research`; a saved response state transition refreshes that binding. No open search, model/provider selection or extra answer POST.
- Users supply 1–5 precise canonical HTTPS URLs and all bounded limits. Network host policy is read, never silently enabled; closed/expired/missing source gates show unavailable and prevent a new enabling grant. Network/policy expiry updates the visible state without a network request.
- Preview explains whole per-run allocation, total allocation, no refund for unused/unknown allowance, one round, zero research model calls, explicit re-asking and replacement renewing grant limits/expiry. Replacement only revokes this feature's linked automatic work; manual collection is unaffected.
- Policy saves carry the exact expected revision. A malformed/lost/5xx/timeout acknowledgement locks writes before sending and retains the original attempt across tab remounts for the same API/topic. GET showing the same revision remains locked (it cannot exclude a still-in-flight commit). GET showing a newer revision reconciles to the current policy without claiming that this browser's save won. Known 4xx/CAS rejection requires a fresh policy read before another explicit save; no automatic PUT retry.
- A cancellation is sent once to the exact run, with `{}`. Lost, invalid, rejected and successful replies all retain the cancellation attempt across remounts, preventing another POST. Recovery only reads recent directory or the original response, never guesses a child task by key. Run/response/policy/collection identity cannot rebind; an observed child index ID cannot be replaced.
- Component lifetimes are keyed by actual API object/topic/response. Aborted or superseded reads/writes cannot populate a new identity, even when synthetic fetch ignores abort. A late interrupted save retains its original topic's unknown lock.

Validation environment: existing Node v24.22.2 at `/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin`, existing installed dependencies; jsdom and synthetic fetch only. All npm commands below ran from `apps/client`, with that directory prepended to PATH. Full stdout/exit evidence is in `author-frontend.log`.

| Actual command | Result |
| --- | --- |
| `node --version` | v24.22.2, exit 0 |
| `npm run typecheck` | exit 0 after initial fixes |
| `npm test -- src/research.test.tsx` | initial 98/98, then 101/101, both exit 0 |
| `npm test` | initial 401/401, final 405/405 across 16 files, exit 0; final includes all 102 research cases |
| `npm run build -- --outDir /private/tmp/vka-dev023-frontend-dist` | typecheck + Vite successful, exit 0 |
| `npm run build -- --outDir /private/tmp/vka-dev023-frontend-final-dist` | final typecheck + Vite successful, exit 0; final usable build for coordinator |
| `git diff --check -- apps/client/src/ChatPanel.tsx apps/client/src/Workspace.tsx apps/client/src/styles.css` | exit 0 |

Actual failures/warnings retained:

- First `npm run typecheck --prefix apps/client` (repo cwd) exited 1: accidental navigation prop forwarded to ChatResult and misspelled source error helper import. Fixed by keeping navigation on ResearchOutcome and using existing `sourceError`; subsequent typechecks/builds pass.
- Initial 98-case run emitted TimeoutOverflowWarning because the synthetic source authorization date far in 2030 reached an existing SourcePanel timer. Changed that source fixture to `Date.now()+600000`; subsequent runs do not emit it. Production research expiry timers are bounded and tested for successive policy/source expiry.
- An exploratory `rg` using an incorrect `packages/vka_core/*research*` glob exited 1 (`zsh: no matches found`); corrected inspection used `packages/core/vka_core/research.py`. No source modification resulted.
- Vite reports that the explicit `/private/tmp` output directory is outside project root and will not be emptied. Builds succeed; no deletion flag used.
- `.gitignore` ignores `*.log`. The requested log exists on disk; coordinator must explicitly include it if it belongs in a reviewed commit. No ignore rule or index changed by this author.

Coordinator follow-up (not claimed as completed here): real browser and synthetic API/PG/worker integration, independent review, task/shared-doc updates and final integration. Suggested browser path: source host grant → 自动补采 exact URL grant → persist a no-candidates response → inspect its linked research → refresh collection/index progress → explicitly ask again; separately cancel an in-flight decision and confirm only its actual linked work stops. Verify 404/source/network-closed messaging and reservation/replacement preview at mobile width.

No live search/model calls, real network collection, browser acceptance, DEV015 blocked probes, installation or credentials from other apps were used.
