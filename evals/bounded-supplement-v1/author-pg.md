# DEV019 AUTHOR PG regression evidence

Role: independent test author, **not final reviewer**. Frozen contract:
`docs/tasks/DEV-019.md` v0.1.0. Shared branch:
`task/DEV-019-bounded-supplement`; starting HEAD:
`4571c7d1f811e79b7deae78a6a388349e469a85c`.

## Scope

Owned files: `tests/integration/test_supplement_pg.py`, this note, and (explicitly
authorized after core readiness) `evals/bounded-supplement-v1/author-pg.log`.
No implementation, shared task/docs, Basic Memory, or historical migration edits;
no commit, push, additional agents, or DEV015 signal probes.

The tests use the existing guarded per-test `pg_dsn` fixture, real PostgreSQL
transactions and synthetic source bytes/1024-dimensional unit vectors. Repository
tests call actual extraction and publication. One actual `source_worker.poll_sources`
path injects only fetching, retaining the real supervised HTML parser, request
admission, persistence, child handoff, publication, and subsequent unchanged stop.
No runtime web requests, external model/provider calls, or model downloads.

Covered: canonical stable URL IDs and duplicate rejection; all supplement inputs
in idempotency fingerprints; durable by-key/by-ID recovery and shared legacy key
namespace; new-receipt-only metadata; strict numeric/question/URL validation;
same-URL normalized-text no-new stop with unchanged fact/index/history identities;
staleness after data/index revisions; partial changes with complete topic snapshot;
different URLs with identical text and distinct provenance; old upload reindex
behavior; owner/scope/grant isolation; counted redirects; revoke/expiry/policy,
scope, cancel, lease and deadline fences before handoff and at child publication;
single attempt, queue-time deadline propagation; terminal-write stop rollback;
historical-version/current-version distinction; missing-result rejection; child
index failure never reported as complete.

## Commands and status

The user initially requested drafting without execution; no tests were run during
that period. The user subsequently declared the core/API/004 migration ready and
authorized the focused PG run and raw log below.

Static draft checks: `.venv/bin/ruff format tests/integration/test_supplement_pg.py`
and `.venv/bin/ruff check tests/integration/test_supplement_pg.py`. Initial draft
line-length findings were corrected before the PG run.

Focused run (repository root; no model/report switches):

```sh
set -o pipefail
PYTEST_ADDOPTS='-k "test_supplement_pg or test_source_jobs_pg or test_source_pipeline_pg or test_source_fix_regressions_pg"' \
  .venv/bin/python -u scripts/test_pg_queue.py 2>&1 \
  | tee -a evals/bounded-supplement-v1/author-pg.log
```

The existing harness provisions a fresh PG17 cluster under `/private/tmp/vka-pg-*`
with a private Unix socket and the fixture's ownership marker. It runs the selected
integration modules, its existing queue restart durability check, then stops and
removes only that cluster. `-k` deselects unrelated integration tests; HTTP coverage
belongs to the main implementer. No DEV015 signal suite is selected or invoked.

## Results (2026-11-05)

Environment: macOS arm64, Python 3.11.16, pytest 9.2.0, PostgreSQL 17.11 (Homebrew),
installed repository `.venv`; real PG migrations including additive 004. Vectors
and downloaded source bytes are synthetic; parser and database paths are real.

| Attempt | Result | Interpretation |
| --- | --- | --- |
| Sandbox harness | initdb exited 1, no tests ran | Repeated the same authorized owned-cluster command with sandbox escalation; no installation/configuration changes. |
| First PG run | 73 passed, 14 failed, 300 deselected; 14.10s | Author helper called `fetchall()` after `UPDATE` without `RETURNING`; setup failed before the affected assertions. Added `RETURNING`. No implementation edits. |
| Second PG run | 89 passed, 1 failed, 300 deselected; 14.75s | Added three remaining contract cases. One author assertion compared separately evaluated INSERT timestamps too strictly; replaced with database wall-clock bounds around submission. |
| Final PG run | **90 passed, 300 deselected; 16.48s; exit 0** | **65 new supplement cases + 25 existing source regressions.** Also `PASS: restart retained queued task and stable event IDs`. |

The raw append-only run output, including both failed author drafts and the final
pass, is in [author-pg.log](author-pg.log). The final module breakdown is 65
supplement, 14 source_jobs, 8 source_pipeline, and 3 source_fix_regressions cases.
There were no selected-test skips. The worker test verifies committed request
admission, actual supervised HTML parsing, current publication, and a second run
stopping without another import/generation; it also verifies distinct log messages.

Final static checks: `.venv/bin/ruff check tests/integration/test_supplement_pg.py`
and `.venv/bin/ruff format --check tests/integration/test_supplement_pg.py` pass.
No product defect was established by these focused tests; both test-draft defects
were corrected locally and their raw failures retained. No implementation changes
were requested or made by this author. The final post-run test-file edit is a
comment correcting the timestamp explanation; executable test code is unchanged.

Post-run working-file SHA256 (`shasum -a 256`, observed after the final run):

| File | SHA256 |
| --- | --- |
| `tests/integration/test_supplement_pg.py` | `d3375a0ccfc1d5121dec1cd8802cf032aed4ecd495ba560ea3e6df345a11851e` |
| `packages/core/vka_core/source_jobs.py` | `10de6391ad7a6de105ed49d11d08e219e85bc73df67d28cc8aedc15a9b49c73c` |
| `packages/core/vka_core/source_worker.py` | `14108418348c5f221748dcb29c0d4fa98a682d73b39f78cbdb63af971873ac03` |
| `packages/core/vka_core/sql/004_bounded_supplement.sql` | `228e6e31faae7461c39aac4a79edadc0d86eb95aa79fd337c4b3b573f1bcad4e` |

This author report does not assert final independent review, semantic answer
quality, real provider behavior, or full MVP acceptance. Main owns HTTP/offline
validation and shared documentation; final review remains a separate role.
