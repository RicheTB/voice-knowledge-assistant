# DEV-022 independent review

Verdict: **changes requested** for this engineering slice. The two reproducible gaps below conflict with the frozen erasure/file-handling contract. This is not an MVP or real-model-quality assessment. Review is against branch `task/DEV-022-topic-privacy`, HEAD/base `e44b73a4888e63ccfe4fbf5ec46e10755d1f2673`, with uncommitted implementation; author work continued concurrently.

## Findings

1. **P1 — Free-form billing strings remain queryable after purge and can be written later.** `privacy.py` redacts only `reason` and `actor` in receipt events and deactivates grants; it retains grant and operation `spec`, including freely supplied `price_version`/`model_id`. `billing.py` accepts arbitrary validated ASCII keys as `receipt_key` and inserts them unchanged even during numeric-only reconciliation after purge. The synthetic PG probe puts `PRIVATE-price-label` in price_version, purges, then settles unknown usage with `PRIVATE-late-receipt-key`. Both grant and operation specs retain the first string and the late receipt retains the second; reason is correctly absent from the event. These are allowed user-supplied text channels, not a claim that every normal price label or receipt identifier is private. They violate the stated guarantee that only necessary numeric/status/association facts remain and allow private prose to be retained or reintroduced. Determine which financial fields are actually needed, replace unconstrained user labels/keys with nonreversible identifiers or a constrained trusted vocabulary as appropriate, and preserve retry and financial reconciliation semantics. Add pre-purge and late-write regression checks, including old data and idempotency.

2. **P2 — CLI follows symlinked ancestor directories and accepts hardlinked manifest input.** `privacy_cli.py` `_absolute` checks only the final component; `O_NOFOLLOW` likewise protects only that component. `_write(alias/output.json, ...)` succeeds where `alias` is a symlink to a different directory, and `_manifest` accepts a hardlink to a regular file. Both are reproduced by the file-only probe. A new output can therefore be placed in a location different from the literal directory the operator reviewed; the frozen CLI contract says no links. Use directory-descriptor traversal that rejects symlinks at every component, verify file type/link count as required, and retain exclusive creation and atomic checks against races. Clarify if hardlinks are intentionally allowed for read-only inputs and align contract/tests accordingly. The probe creates only fresh files under pytest's temporary directory; it does not overwrite a target.

## Review observations and limits

- Read required AGENTS.md, CONTRIBUTING.md, README.md, ARCHITECTURE.md, and DEV-022 ticket. Traced owner → scope → subordinate locking, scope fencing, late billing, replay identity/confirmation and recovery, CLI file operations, and the global recovery/late-response UI wiring. No additional concrete deadlock, resurrection, manifest identity or UI binding defect was established in this review; that is not a proof of their absence. Existing author PG replay and UI tests were inspected, not claimed as independently rerun; actual pg_dump/restore was not repeated per scope.
- The probe checks surviving text and late manual reconciliation using synthetic PG only, not a provider. It also checks two link cases locally. It asserts observed defects, so **passing probe tests confirm the counterexamples**, not acceptance. Probe resides in `test_review_probe.py`.
- Initial sandboxed harness attempt exited 1 at `initdb` with a `CalledProcessError`; captured stderr was not exposed by the harness. An authorized escalation enabled private scratch PG. First elevated command with `--ignore=tests/integration` unexpectedly collected 451 tests because the harness explicitly supplies that directory; after the two probes passed it started billing/cache/chat integration cases. I interrupted it immediately (exit 130); those incidental results are not treated as verification. No DEV015 abnormal-signal probe was run, rewritten, or delegated. The harness finally stopped/removed its owned scratch cluster. The final command used an explicit `-k` filter: 2 selected, 449 deselected, 2 passed; owned PG restart persistence check passed; exit 0. The harness necessarily creates a private Unix-socket cluster and tests a normal owned restart.

Exact commands (repository root):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider --ignore=tests/integration evals/topic-privacy-v1/reviewer/test_review_probe.py -s' .venv/bin/python scripts/test_pg_queue.py
PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider -k "test_billing_free_text_in_identifiers_survives_and_returns_late or test_cli_parent_link_and_manifest_hardlink" evals/topic-privacy-v1/reviewer/test_review_probe.py -s' .venv/bin/python scripts/test_pg_queue.py
```

The first command was attempted once sandboxed (initdb failure) and once escalated (interrupted as above). The second ran escalated and succeeded. PostgreSQL 17.11, Python 3.11.16, pytest 9.2.0; no provider/network/download/credentials used.

## Initial and final hashes

Initial and final SHA-256 values for the reviewed focus files matched (author may change other files concurrently):

```text
082a2a7d1d2e1b9941e98476cd3c2139123ca73e1d64534e2694ea7820f3f438  packages/core/vka_core/privacy.py
05ad79ab7057e7a16d0865082ed52d24a96789068c8a89657fbad3b029dbd65b  packages/core/vka_core/privacy_cli.py
4c9cb17aaa499a4dfc0ca734aba11992cf8c2cb2f8db1903ea241b10fb5ec3b0  packages/core/vka_core/billing.py
aee95a9d406cf353d23538ced2c9f6a523dac97c523361ac688f2e1749c05b06  packages/core/vka_core/vector_store.py
79bb4c0679800e35964b1b594c90744f2a45cb862a620ec87916c040bb10fa86  packages/core/vka_core/vector_sql/005_topic_privacy.sql
5025124dc8eebc2bc1f17784b4f9a3e0baef9d4adb774edceabffaa63c5c69f6  apps/client/src/PrivacyPanel.tsx
75591f3dcba9611809941928a9041d90c5058b524d2c485dbf8fa2a8f3d7b3fb  apps/client/src/Workspace.tsx
76ab8e31d61f75291b761a4b2d781f4a03ec985388df382addde2f73946a86e4  apps/api/vka_api/privacy_routes.py
```

Hash command: `shasum -a 256 packages/core/vka_core/privacy.py packages/core/vka_core/privacy_cli.py packages/core/vka_core/billing.py packages/core/vka_core/vector_store.py packages/core/vka_core/vector_sql/005_topic_privacy.sql apps/client/src/PrivacyPanel.tsx apps/client/src/Workspace.tsx apps/api/vka_api/privacy_routes.py`. These hashes do not cover the whole evolving worktree.
