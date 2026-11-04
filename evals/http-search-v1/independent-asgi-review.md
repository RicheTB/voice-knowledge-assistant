# DEV009 independent ASGI review update — awaiting PG/final freeze

Execution: independent-http-1793798964909119000/pytest.log, **47 passed in 0.61s**.
Command and exact before/after source hashes: that directory's receipt.json.
Of these, 26 are independent core probes and 21 are additional actual-ASGI/factory probes.
No network socket, real model, or PG was used in this run. Real FastAPI router, LocalHTTP middleware, SearchService and threadpool were used; repository and encoder were synthetic substitutes.

Newly executed:

* Enabled and disabled app construction, startup, health, unauthorized search: patched psycopg.connect, subprocess.Popen, BgeM3Encoder, verify_assets and configured-asset Path.open/stat to fail on invocation. All passed without I/O.
* Strict JSON duplicate keys, NaN, overflow float, unknown owner/profile, bool integer, surrogate/NUL, UTF16 input, raw query byte overflow, query params and duplicate chunk IDs rejected before service dispatch.
* Real route failures at status/acquire/search/final/release mapped to static 503 retrieval_unavailable, no-store; synthetic private query/error sentinel absent from response, captured logs and stdout/stderr.
* Actual combined operation: block one SearchService encoder, verify second search returns 429 without second encoder; hold seven concurrent resolve operations; cancel all eight outer ASGI transport tasks; verify middleware still has 8 slots occupied, ninth business call returns 503, health remains responsive. Release operations and verify zero held slots, reusable search lock, no detached sends. Repeated both successful-query and failed-query endings.

Observed main-produced PG log (read-only): evals/http-search-v1/pg-and-http.txt currently records 148 passed / 1 failed. Failure is existing test_vector_store_pg.py exact hit-field assertion, caused by newly added chunker/ordinal columns in _visible_query. Main integration must decide/update the intended additive output contract and rerun before final acceptance. This log observation is NOT a reviewer-run PG result.

Initial sandbox failure evidence remains intact in baseline-1793798653910454000. Main has copied reviewer PG tests to tests/integration/test_search_independent_pg.py and reported only formatting/import cleanup; semantic equivalence will be checked at final sign-off.

Coordination note: explicit send_message_to_thread attempt to native ancestor was rejected by the tool ('cannot send to your native ancestor'); no outgoing message was delivered by that connector. Review findings are available in this file and commentary for the coordinating parent. No unsupported agent-channel/tool or filesystem mailbox was used.

Verdict: current independent offline/ASGI probes pass; final signature withheld until completed PG/model receipts and main's final source freeze.
