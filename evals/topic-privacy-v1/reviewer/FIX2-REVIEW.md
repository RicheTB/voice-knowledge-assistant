# DEV-022 fix2 independent review receipt

Verdict: **pass for the reviewed DEV-022 engineering slice**, with the nonblocking documentation wording correction below. The previously reproduced preflight directory-replacement redirect no longer occurs in the targeted probe. The billing implementation is unchanged from fix1, where the independent synthetic PG billing probe passed. This review assesses retention of literal prose and stable duplicate protection against the user's clarified contract; unkeyed pseudonyms remain linkable and low-entropy keys guessable, as documented. It is not an endorsement of anonymity or secrecy.

## Evidence and scope

- The original failed deterministic directory-swap probe now passes: while the mock DB call renames the validated directory and creates a replacement, output remains in the opened original directory; no output appears in the replacement. Fix2 holds the verified parent FD from preflight through the database call and final exclusive create.
- Four independent synthetic checks confirm the parent FD is closed after success, output collision, database failure and preflight failure. A collision after the DB return produces exit 3, reports committed output failure, and preserves the competing file. Database errors return 2 with the outcome-unknown message. All use fake repositories and owned pytest directories.
- `docs/topic-privacy.md` accurately explains unkeyed SHA linkability/guessability, retention of owner/topic and financial associations, trusted-operator manifest use, hash not signature, and no automatic unhold. **Nonblocking wording nit:** the sentence “其他主题不能借用已经匿名标识化的旧key结算” uses “匿名标识化” despite the preceding explicit statement that the identifiers are not anonymous. Change that phrase to “假名化” or “摘要化” for consistency.
- The user reports a successful full UI synthetic true-PG purge/download/relogin/recovery flow with no SDK use or spend. This reviewer did not independently run it. Prior reviewer PG, worker, replay and UI observations/limits remain in immutable `REVIEW.md` and `FIX1-REVIEW.md`; this focused rereview does not claim exhaustive concurrency, full MVP, recovery completeness, secure physical erasure, or real-model quality.

## Commands and raw output

```sh
set -o pipefail
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider evals/topic-privacy-v1/reviewer/test_fix1_probe.py::test_reviewfix_cli_preflight_parent_replacement_not_redirected evals/topic-privacy-v1/reviewer/test_fix2_probe.py -v 2>&1 | tee evals/topic-privacy-v1/reviewer/fix2-probes.log
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider tests/test_privacy_cli.py -v 2>&1 | tee evals/topic-privacy-v1/reviewer/fix2-cli-pytest.log
```

Both commands exited 0: respectively 5 passed and 13 passed. No PG rerun, provider, network, credentials, dependencies, or DEV015 abnormal-signal probes. The earlier review's PG result was recorded in its report; no persistent raw log was saved at that time, and none has been reconstructed. The original report and probes and fix1 report/probe remain unchanged.

## Source identity

Initial and final SHA-256 hashes for the reviewed files matched:

```text
5f4cd9e039e9bbc6771e2e0527198131840196aed41041391488b6c116872733  packages/core/vka_core/privacy_cli.py
92d3910627bcbf3af6b107032f4f92ddb9f3175be79a93f6b488776b3c772ed2  packages/core/vka_core/privacy.py
8cd6b1a45872e338b53d62f13de7bc7d87ef65b5c2aad707e8f23bb5c96c8ddd  packages/core/vka_core/billing.py
3183cf33fd6e97c91b870295f892e3752d9d97540293c240c44347c76412706a  docs/topic-privacy.md
```

HEAD remained `e44b73a4888e63ccfe4fbf5ec46e10755d1f2673`; the reviewed implementation is uncommitted, so these hashes identify the files rather than a commit. Log SHA-256: `fix2-probes.log` 4438a0860558bcd7f192febe5e912a32faf5e39ce6ad4239b4ddb4a255baa753; `fix2-cli-pytest.log` 96a3307423dbd69cf46a89adc90df2973023c9044a094f0339304d47485e7899.
