# DEV009 independent initial review — NOT final approval

Repository: /Users/zyb/Desktop/mcp/voice-knowledge-assistant
Base HEAD: 90edb383591cd59cdf7a01a03af2371f5f7fb96c; branch task/DEV-009-local-search-http.
Read AGENTS v0.3.0, README, CONTRIBUTING v0.4.0, ARCHITECTURE v0.9.0, DEV009 frozen contract v0.1.0.
The repository is concurrently changing; this is an initial review only. No repository/basic-book changes, no commit, no secret/config file reads, no real PG or model execution by reviewer.

## Executed evidence

* baseline-1793798653910454000/pytest.log: **84 pass / 17 fail**. All 17 failures in existing tiny-child encoding supervision tests. Independent `/bin/ps -o rss= -p $$` returned `operation not permitted` under sandbox. Failure log retained unchanged.
* baseline-ps-allowed-1793798694081785000/pytest.log: **101 pass**, same test selection using approved local process observation; no real model or external network. This includes existing HTTP 8-slot cancellation tests and existing encoder child tests. These are independently rerun existing tests, not newly authored tests.
* independent-initial-1793798755357486000/pytest.log: **26 pass**, newly authored test_independent_search.py against current source. Fake repository/encoder plus real final repository method with fake transaction/SQL. Tests check ordering, no reader before encoding, profile/no-active preflight, acquire/search/final/release faults, release error suppresses success, same-generation index ABA and data changes, latest-generation acquisition after encoding, resolve revisions/missing, complete-search capacity through release, shutdown flag, final scope-lock ordering and second lease check.
* Every execution directory records command/exit code and before/after source SHA256 in receipt.json. Shared-workspace changes in those receipts are not attributed to reviewer.

## Static review and concrete risks

1. **Historical `resolve_leased` is not a valid final HTTP validation API.** It permits retired readers by design and can return old-lease evidence after A→B→A. New `resolve_current_snapshot` now checks active generation, index_revision and data_revision under the scope lock; independent fake-transaction tests pass. Real SQL lock/rollback semantics still require the attached PG tests.
2. **Filtering alone cannot detect data ABA or deletion of an unrelated source.** Whole-snapshot data_revision must be compared, including empty candidate results. Current new final method does this statically. Attached PG tests deliberately include data A→B→A and unseen-source tombstone; do not weaken expected 409 to empty 200.
3. **Acquisition/release unknown outcomes must not be retried or treated as rollback.** Current SearchService releases known leases in finally and release VectorError suppresses success; tested. Acquisition failures can leave an unknown TTL-bound lease; this must remain documented rather than claimed leak-free.
4. **One search limit must span preflight→encode→lease/search→final→release.** New SearchService threading lock currently spans that region; independent synchronous contention test passes. Existing LocalHTTP shield retains 8 real operations after request cancellation. Combined actual-route 1-search/8-HTTP tests remain pending for final review.
5. **Shutdown and errors must not print private context.** Existing encoder uses static errors and suppressed child streams, 0700/0600 temp files and cleanup. New routes whitelist response fields and static error mapping. Factory constructs repository/service without a DB connection or asset verification (static); adversarial factory/actual-route probes remain pending.
6. **Pinned local model only.** Static local_encoding/BgeM3Encoder uses pinned manifest digest + all assets verification, local tokenizer file and ONNX file, offline child flags, 2 intra-op/1 inter-op sequential threads, no fallback/download. Query passes wall_seconds=30 and same 4GiB sampled monitor. No real model run by reviewer.

No newly proven implementation blocker from the 26 independent tests at this point. This is NOT PG/HTTP/model end-to-end acceptance and NOT final hash sign-off.

## Executable PG tests for main integration

`test_independent_search_pg.py` contains real synthetic-vector PG tests. Reviewer did not run them and did not start PG. Main can integrate into the existing scratch-cluster harness or add an invocation within its existing isolated PGTEST_DSN/PGTEST_CLUSTER_ROOT environment:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/private/tmp/vka-dev009-review UV_CACHE_DIR=/private/tmp/vka-uv-cache \
  /Users/zyb/Desktop/mcp/voice-knowledge-assistant/.venv/bin/python -B -m pytest \
  -p no:cacheprovider -p pg_review_plugin \
  --basetemp=/private/tmp/vka-dev009-review/pg-main-tmp \
  /private/tmp/vka-dev009-review/test_independent_search_pg.py -ra
```

Plugin reuses the repository's guarded scratch-PG fixture; each test gets its own database. It refuses non-scratch cluster roots and does not use ordinary VKA_DATABASE_URL. Requires main to retain its explicitly provisioned PGTEST variables. Synthetic vectors only; no model loading. Scope-lock/expiry tests contain bounded synchronization delays.

After main freezes final source, reviewer will rerun needed independent tests, inspect final docs and real integration receipts, and issue SHA256-specific acceptance (or explicit remaining findings). Any later source edit invalidates that acceptance for the edited files.
