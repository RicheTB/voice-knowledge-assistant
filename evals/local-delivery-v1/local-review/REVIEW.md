# DEV015 B independent review — interim, 2026-11-05

Scope: read-only repository; writes only /private/tmp/vka-dev015-local-review; no BM/Git changes, no agents, no supplier/download calls. All clusters independently created here. Current tested snapshot local_mvp.v2.py SHA256 1f06911a28b7fa3be572a6c111915219a2e3d1d7d49d0f827c2ba042ad152a20. Original local_mvp.frozen.py SHA256 ee565384bc82d4b19c40eaa174a96b5c241a70d435d77671850d6786b7fb1740. Only diff: line 258 0700→448. Original init failure preserved 01-init.json; fixed real init/backup/restore pass 11–13.

## Confirmed findings (more probes underway)

### R1 P1: SIGINT during pg_ctl startup leaks a live owned PostgreSQL server

scripts/local_mvp.py:268–269,280–282. `started=True` is set only after blocking pg_ctl returns. A real Ctrl-C while pg_ctl starts the server interrupts subprocess.run; finally skips stop because started is still false. CLI returns 2 but postmaster remains alive, lock is released, subsequent invocations refuse as unclean.

Actual unmodified-v2 command: `/Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B /private/tmp/vka-dev015-local-review/local_mvp.v2.py backup --root /private/tmp/vka-dev015-local-review/original-v2 --output /private/tmp/vka-dev015-local-review/interrupted-backup`.

Reproduction is the final block in phase2.py: launch command, poll own pgdata/postmaster.pid every 0.5 ms, send SIGINT to launcher on appearance; wait exit, then inspect own postmaster. 30-interrupt-backup.json records rc2/local_operation_failed and PID 57842 alive. No monkeypatch, wrapper, fake PG or foreign process. Reviewer stopped only that self-created cluster; 31-interrupt-reviewer-cleanup.json confirms no pidfile. Boundary: tested backup, not SIGKILL/power failure. `serve` installs custom signal handlers, so do not assume identical Ctrl-C behavior there.

### R2 P2: --review-only still permits general business writes

scripts/local_mvp.py:448–452 leaves imports, workspace and chat enabled. Restored held root correctly refuses normal run and starts only API/Redis in review mode, with no key and no workers. Nevertheless authenticated real HTTP requests created a topic (200), changed existing explicit memory version 1→2 (200), and enqueued a TXT import (202). Eight persistent tables changed. This exceeds a review-only reconciliation page; it is not a claim that credentials bypass auth or that a worker/model ran.

Command: `.../.venv/bin/python -B /private/tmp/vka-dev015-local-review/local_mvp.v2.py run --root /private/tmp/vka-dev015-local-review/held --review-only`. Exact bodies/statuses in 29-review-writes.json; DB changes in 29-review-db-delta.json; reproduction phase2.py. Unknown operation stayed unknown/reserved=20/actual=NULL; explicit billing reconciliation endpoint deliberately not invoked because a reconciliation UI may legitimately need it. If “review-only” intentionally means only “no automatic worker/provider”, narrow the contractual/UI claim explicitly; currently no source-level review-only mutation guard exists.

## Positive evidence to date

- Real installed PG17, pgvector 0.8.6, Redis and API, existing BGE assets hashed, no BGE inference.
- Environment-poisoned init (PGHOST/PGSERVICE/PGOPTIONS/VKA_DATABASE_URL/VKA_TEXT_API_KEY/proxy) succeeds against its own root.
- Real pg_dump + fresh pg_restore preserve exact table/sequence inventory and unknown ledger reservation=20 (24–26).
- Normal run owns API + sources/imports workers + Redis; killing own imports worker causes launcher failure and all its children stop (20–22).
- Running lock rejects concurrent backup; normal run rejects restore_hold (21,27).
- Review run SIGTERM stops children and PG; no worker and no text key (28).

Initial sandbox loopback EPERM preserved 00-sandbox-failure.txt; authorized local socket execution used thereafter. Not a product defect.

### R3 P1: effective PostgreSQL config can redirect startup outside the owned data root or clobber an unrelated file

scripts/local_mvp.py:250–275 checks only four endpoint settings, not effective data_directory/external_pid_file or controlled PG config identity. Reproduction phase4.py adds `data_directory='/private/tmp/vka-dev015-local-review/unrelated-pg/pgdata'` to its own original-v2 pgdata/postgresql.conf. The target is a freshly reviewer-created surrogate cluster, not a user's service. Unmodified launcher starts that different cluster before any system_id check; pg_ctl times out and CLI rc2 leaves it alive. Its pg_control hash changes and postmaster.opts is created (60-foreign-data-dir*.json). The reviewer explicitly stops the surrogate with pg_ctl -D that exact path (64-reviewer-foreign-cleanup.log).

A second, independent clean retry phase4b.py adds `external_pid_file='/private/tmp/vka-dev015-local-review/unrelated-important-file'` to the same owned config; that target pre-exists with sentinel text. See 65-external-pid*.json for whether the backup overwrites/removes it. The first attempt (61) was confounded by the preceding live surrogate occupying the socket; it is preserved and is NOT used as evidence of overwrite. Preconditions/boundary: same-user config drift or tampering, not remote unauthenticated exploitation. The launcher deliberately checks endpoint drift, so data-root/output redirection must be checked before spawning PostgreSQL; post-start system_id verification is too late. No actual unrelated user service or file touched.

### R4 P2: symlinked runs/redis subdirectories escape the owned root

scripts/local_mvp.py:501–502,526–549 never applies private()/absolute() to these directories. Reproduction phase3.py renames its own restored/{runs,redis}, replaces them with links to BASE/outside-{runs,redis}, then runs --review-only. Actual Redis/API reach serving; socket appears in outside-redis and logs in outside-runs (50-symlink-runtime.json). Root symlinks are correctly refused (48), but descendants are not. No pre-existing cache/socket was adopted; this finding is confined to unchecked output placement and private-directory invariants. Runtime stopped cleanly and links were restored by reviewer.

### R5 P2: unchanged backup does not bind model manifest/build content

scripts/local_mvp.py:685–698 stores asset/model/dist paths only; resources() hashes backend .py/.sql only. restore:750 skips model validation. Reproduction phase3.py points its own stack at copies of the real model manifest and real built client, takes backup, then changes that copied manifest revision from 5617a9f61b028005a4858fdac845db406aefb181 to f*40 and replaces copied index.html. With backup manifest/dump unchanged, restore succeeds rc0/restored_stopped_hold (51,52). 52-asset-drift.json preserves old/new content hashes. Existing 2.28GB model files were never modified; real model hashes were verified at init. This is a missing fixed restore prerequisite/artifact identity, not a claim that row restoration failed or that ONNX inference ran. Exact installed dependency lock and launcher code are likewise not included in resources, but those additional drift cases were not executed.

## Additional negative results

40 corrupt dump→backup_hash_mismatch; 41 changed backend resource map→backup_version_mismatch; 42 wrong row count→restored_facts_mismatch with target ready=false and PG stopped; 43 duplicate JSON key rejected; 44 symlink dump rejected; 45 nonempty and 46 existing empty roots rejected without touching sentinel; 47 root mode 0755 rejected; 48 root alias rejected. 49 proves exact source table/sequence inventory unchanged after failed restores. 63 malformed PGDMP with matching manifest digest fails actual pg_restore, target ready=false and no running PG. 62 occupied loopback API port remains open and launcher does not start its PG.

2026-11-05 primary author acknowledged R1 and chose to harden R2 (the earlier intended meaning was no worker/key, not strict DB read-only). Keep R2 as observed behavior and a pending agreed hardening, not an authentication exploit. Await new frozen source for retest; original evidence must remain.
