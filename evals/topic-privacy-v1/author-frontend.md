# DEV022 frontend implementation evidence

Scope: PrivacyPanel.tsx, privacy-contracts.ts, privacy.test.tsx, Workspace.tsx and necessary styles only. Shared task/BM/backend belong to the coordinator. Shared checkout, no branch/commit/install.

## Coordinator integration (2026-11-05)

- Manifest canonical SHA-256 bytes confirmed by coordinator: omit manifest_sha256; sort keys; compact JSON; ensure_ascii=False; UTF-8. Implemented with browser WebCrypto, preserving the exact date string. No digest/network/provider mock is substituted for the digest success checks (local Node24 WebCrypto in jsdom).
- Frozen receipt/preview do not expose owner_id/instance_id. Download requires a user-entered expected owner and checks original topic/key/purged_at. Optional expected instance is checked; successful downloads pin owner/instance for subsequent downloads in this connection. Backend separately validates its configured owner; the client does not borrow identity from another page or claim to know server configuration.
- **App.tsx remains outside frontend write boundary.** A purged topic is hidden after page reload, so Workspace-only integration cannot expose recovery when no topic exists. Coordinator must mount exported `PrivacyRecovery` in connected Session outside topic selection. Signature: `{api, onStart?: (topicId:string)=>void, onPurged?: (topicId:string)=>void}`. Keep it mounted independently of the selected Workspace; `onStart` should clear selected Workspace (`setTopic(null)`) so all old search/chat requests unmount, and `onPurged` should refresh the directory. It renders original topic/key manual recovery and never POSTs. The component is tested independently. This is required final integration, not claimed complete by this frontend author.

## Implemented behavior

- `privacy-contracts.ts`: exact preview/counts/receipt/manifest fields, fixed retained tuple, original topic/key/receipt date binding, canonical UUID/lowercase SHA/ISO timestamp validation, connection-scoped WeakMap of original attempts; strict manifest identity and real WebCrypto recomputation.
- `PrivacyPanel.tsx`: explicit GET preview; full cleared/retained boundaries and six counts; exact original topic input and backup acknowledgment; synchronously remembered UUID before a single POST. Cancel does not write. Abort/network/invalid receipt/404/409/5xx remain original-key GET-only, without preview replacement or another POST. Explicit validated server-manifest JSON download only after a valid receipt; missing WebCrypto, bad identity/hash and late fetch/digest cannot export.
- `Workspace.tsx`: privacy tab separate from logical source removal; clears source/search/chat/supplement state and unmounts pending content views. Topic/API replacement remounts the inner lifetime. After an attempt, the Workspace stays in recovery mode; successful directory refresh does not discard its receipt/download. Restored receipt view does not render the deleted title or old content.
- `styles.css`: existing panel/confirmation/check-label styles plus a small count grid.
- `privacy.test.tsx`: 30 focused synthetic tests, including confirmation/cancel, timeout and one-POST recovery, 404/409/unknown, API/topic/late receipt isolation, cleared search/resolve/history, hidden-topic recovery, exact response validators, download gating, cross-owner/topic/key/instance/date/hash rejection, and digest completion after unmount.

## Validation and failures

Environment: existing dependencies; Node24.22.2 at `/private/tmp/vka-node24/node-v24.22.2-darwin-arm64/bin`; no install/branch/commit. All API/provider/external data are synthetic; no real backend/browser acceptance claimed.

- Initial `npm run typecheck` before adding tests: exit 0.
- Initial `npm test -- src/privacy.test.tsx`: 28/28 passed.
- Initial `npm run build` after tests: exit 1 because this project does not include `@types/node`, a spy instance was typed unknown, and three test role queries used an unsupported `exact` option. Fixed within privacy.test.tsx using typed Vitest import of Node's existing built-in crypto, an anchor assertion, and supported exact string role names. No dependencies or tsconfig changes.
- Build after those fixes: exit 0, TypeScript and Vite passed.
- Expanded `npm test -- src/privacy.test.tsx`: 30/30 passed (including actual visible history and asynchronous digest isolation).
- Final rerun results and exact output are in `author-frontend.log`.
- `git diff --check -- apps/client/src/Workspace.tsx apps/client/src/styles.css`: exit 0 before final evidence update.

Frontend implementation is ready for coordinator integration and independent review. Shared task/BM/CHANGELOG/API/backend are not edited by this author. Global Session recovery mount remains a coordinator action as described above.
