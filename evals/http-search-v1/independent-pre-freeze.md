# DEV009 pre-freeze status

Independent latest execution: **48 passed in 0.50s** at
independent-provenance-shutdown-1793799101346929000/pytest.log.
All source hashes were stable across this run (receipt.json changed_during_run=[]).
Runs use installed .venv Python, no uv sync/download, no repository cache/bytecode writes.

Added real tiny-child shutdown test: actual SearchService -> encode_vectors -> local sleeping
Python subprocess, synthetic RSS observer. close() stopped the child, joined watchdog,
removed its private directory, freed the query lock only on operation completion and rejected
subsequent search. No model loaded. Real /bin/ps supervision was independently rerun in the
earlier 101-pass baseline.

Main's compatibility correction reviewed: VectorRepository._visible_query retains the
old default output; new provenance=True is used only by resolve_current_snapshot.
Old exact result keys are therefore preserved. The original PG compatibility failure
must remain in evidence and the corrected actual PG run must pass before acceptance.

AST comparison of all function/class definitions in original reviewer PG tests versus
main's tests/integration/test_search_independent_pg.py is **equal**. Formatting, import
cleanup and adjacent SQL string splitting have not changed test semantics.

Main reports first real PG run passed all 13 reviewer-authored PG cases (total first-run
148 passed / 1 compatibility failure). Reviewer inspected initial log but did not execute PG.
Main's offline-final.txt currently records 1317 passed; this is main execution evidence,
separate from reviewer 48 + existing-baseline 101.

No proven open source defect from independent probes. No final hash signature yet: awaiting
main's completed PG/HTTP/model evidence and explicit source-freeze notification.

Initial 17 sandbox encoding failures and all logs remain retained unchanged.
