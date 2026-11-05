# DEV-022 fix1 focused independent rereview

Verdict: **changes requested**. The original billing plaintext and CLI symlink/hardlink counterexamples are addressed in the cases tested; a parent replacement race remains. The receipt-key transform also has an explicit confidentiality limitation relative to the keyed approach proposed for the fix. Original `REVIEW.md` and `test_review_probe.py` were not modified.

## Findings

1. **P2 — Output directory can be replaced between preflight and write, and the CLI reports success.** `privacy_cli.py` `main()` calls `_new_output()`, closes its parent FD, invokes the repository, and `_write()` independently traverses the path again. If the original directory is renamed after preflight and an ordinary directory is created at its original path while the DB call runs, the output is created inside the replacement directory and `main()` returns 0. `test_reviewfix_cli_preflight_parent_replacement_not_redirected` demonstrates this deterministically with a fake repository, no database and only pytest-owned directories. This also applies to an ancestor replacement; refusing symlinks on each traversal does not establish identity across the two traversals. Retain the securely opened output parent directory FD across preflight, DB call and exclusive creation, or compare securely captured directory identity and refuse replacement; ensure all FDs close on every path and preserve committed-but-output-failed reporting. The separately tested replacement after opening the parent for the final leaf write stays pinned and does not redirect to the symlink target.

2. **P2 confidentiality gap — Receipt pseudonyms are unkeyed and susceptible to offline guessing.** `_private_receipt_key` is `SHA256(owner + NUL + original)`, prefixed with a fixed marker. The owner is retained, the algorithm is public, and receipt keys permit human-chosen ASCII; likely private keys can be verified or recovered from a candidate list. A two-candidate demonstration recovered `PRIVATE-preauto` exactly (command below). This does eliminate literal plaintext from the database, and it preserves tested identity behavior; it is not equivalent to a secret-keyed transform against guessing. If the erasure contract requires protection from recovery of low-entropy private text, use HMAC with an appropriately protected stable key, and specify how that key survives backup restoration and key rotation while preserving owner-wide idempotency. If only literal plaintext removal is in scope, explicitly document this residual risk rather than describing this function as keyed or nonreversible.

## Targeted results

- Synthetic PostgreSQL: a single independent probe covers receipts created by automatic settlement and manual reconciliation before purge, late automatic settlement and late manual reconciliation, retry of prepurge auto and late receipts, expected conflict for prepurge redacted manual event, owner-wide reuse conflicts from another live topic for all four keys, removal of literal labels/keys/reason/actor, cleared operation snapshot/hash and preserved monetary totals/reservations. **PASS**. This is not a full financial audit or a test of all concurrency schedules.
- File probe: symlink ancestor and hardlinked manifest rejected; after a parent FD is opened, swapping its pathname to a symlink writes to the original directory and not the redirect target. **PASS**.
- Preflight-to-final-open ordinary-directory swap: **FAIL** (redirection and status 0). Deterministic mocked repository simulates the DB-call interval; it does not execute a destructive DB operation. A rerun isolated this probe and displayed the redirected output assertion explicitly.
- All PG data was synthetic in an owned PostgreSQL 17.11 private Unix-socket cluster. No provider, network, credential, dependency installation, broad suite, or excluded abnormal-signal probe was used. Original report and probe remain frozen.

Exact commands, from repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider -k test_reviewfix_ evals/topic-privacy-v1/reviewer/test_fix1_probe.py -v' .venv/bin/python scripts/test_pg_queue.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider evals/topic-privacy-v1/reviewer/test_fix1_probe.py::test_reviewfix_cli_preflight_parent_replacement_not_redirected -q
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -c 'from hashlib import sha256; from vka_core.billing import _private_receipt_key; owner="fix-owner"; stored=_private_receipt_key(owner,"PRIVATE-preauto"); candidates=["ordinary","PRIVATE-preauto"]; print("Recovered candidate:",next(k for k in candidates if stored == "purged·" + sha256((owner+"\0"+k).encode()).hexdigest()))'
```

The first command was escalated for scratch PG; exit 1, 2 passed, 1 failed, 449 deselected. The harness stopped and removed its cluster in `finally`; its normal restart check is reached only on passing pytest and was not run. The second exited 1 as expected and explicitly showed `receipt redirected into replacement directory after preflight; status=0`. The third exited 0 and printed `Recovered candidate: PRIVATE-preauto`. The first run used the same final probe except the two failure assertions were reordered afterward for more direct diagnostics.

## Reviewed file identities

Initial and final SHA-256 for the three implementation files were unchanged during this review:

```text
92d3910627bcbf3af6b107032f4f92ddb9f3175be79a93f6b488776b3c772ed2  packages/core/vka_core/privacy.py
b2ae8ecc1f328596cd01d83ea2ed3d7a62848b471bb5753ff23d8c4e5b3bbd2a  packages/core/vka_core/privacy_cli.py
8cd6b1a45872e338b53d62f13de7bc7d87ef65b5c2aad707e8f23bb5c96c8ddd  packages/core/vka_core/billing.py
```

Final frozen original hashes: `REVIEW.md` 6478e377b6d2f02581af27d328756d273d339b3427d0043abfffbc80d9132484; `test_review_probe.py` 6bd9e956b6d853caa6862edb558c5f04a5abe500d9aca1e55ece6b34c4099e18. New `test_fix1_probe.py` SHA-256: 3e631d73e6a8341570d14a5f3e1a39f2ba93ce8a0382b2a0dfb9e26cf880f322.
