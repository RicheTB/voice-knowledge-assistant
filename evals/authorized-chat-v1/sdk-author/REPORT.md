# DEV013 bounded SDK R1 implementation receipt

Implementation is ready for independent review; no DEV013 final acceptance claimed.

Repository source edits (only these two files):
- packages/core/vka_core/agent_runtime.py
- tests/test_agent_runtime.py

Contract: AgentRuntimeError(code, *, usage=None). Public str, args and code remain static. usage is either None or an immutable MappingProxyType containing exactly input_tokens/output_tokens. Values are exact nonnegative integers <= 2**63-2 and their sum <= 2**63-2; wire total_tokens must also be an exact bounded integer equal to that sum. No bool/string/float coercion. Malformed or absent usage yields None. No provider body, request id, or sensitive exception cause/context is carried on the public error.

No contract change is needed: cancellation keeps the existing DEV012 static provider_outcome_unknown conversion as explicitly authorized by the follow-up. Successful generate shape is unchanged. Main can read getattr(exc, 'usage', None); current gateway accepts Mapping. Main owns outer answer cancellation/task cleanup, gateway, API, stream and shared documentation.

Implementation records validated wire usage in a fresh ContextVar holder per generate invocation, before content checks, SDK processing and response close. The holder is reset in finally; failures use a validated immutable copy of that invocation's receipt. Buffered raw response collection retains the existing size/timeout limits and allowlists. For streaming HTTP bodies, directly iterating response.stream avoids httpx.aiter_raw's automatic close before validation; the existing response.aclose finally remains the single close owner. Output rejection, SDK-wrapped errors, later SDK processing failures, close errors/cancellation and wall-clock timeout preserve the receipt. Before complete valid JSON/body EOF there is no receipt. Separate runtime.close failures do not reuse an earlier generate receipt.

Actual results (synthetic HTTP through real installed Agents SDK/OpenAI/httpx; no Runner replacement added):

| Phase | Passed | Failed | Skipped | Evidence |
|---|---:|---:|---:|---|
| Existing SDK tests after implementation | 132 | 0 | 0 | sdk-first.txt |
| Expanded SDK tests | 183 | 0 | 0 | sdk-expanded.txt |
| Final SDK tests (52 additional cases over existing suite) | 184 | 0 | 0 | sdk-final.txt |
| Independent review R1 gateway repro | 4 | 0 | 0 | review-r1.txt |

The R1 gateway probe used the current gateway maintained simultaneously by main, without editing it; it is not a frozen final gateway/PG acceptance. Four cases: length, output overrun, refusal, invalid request id. The final SDK source did not change between the R1 probe and final suite; the tests added one more SDK processing failure and explicit no-receipt assertions afterward.

Final ruff check and format checks pass (ruff-check.txt, ruff-format.txt). Earlier style check found one E501 and needed test formatting; formatter corrected it before final verification. No pytest failures occurred in these runs. Counts in the table are separate runs, not additive distinct coverage.

New focused evidence covers immutable copied error receipts; all four reported rejects plus bad object/choices/text; exact integer and sum upper bounds; missing/malformed usage; full body receipt followed by close failure, close-origin cancellation, caller cancellation and timeout, including rejected/missing/malformed/partial JSON bodies; cancellation before EOF; same-runtime sequential calls and busy errors; overlapping distinct runtimes with different/absent receipts; actual SDK reasoning conversion failure after wire validation. Existing tests retain payload/provider/HTTP allowlists, zero retries, response byte limits, logging suppression and trace behavior.

## Final source SHA256

| File | SHA256 |
|---|---|
| `/Users/zyb/Desktop/mcp/voice-knowledge-assistant/packages/core/vka_core/agent_runtime.py` | `3ebb6927405ed59be1fc1e4585ec9ac8f61c53a4cbb1c669b2c3e96b8b91613d` |
| `/Users/zyb/Desktop/mcp/voice-knowledge-assistant/tests/test_agent_runtime.py` | `c5ec3deec9039e05a44063c57c0d0fc84a4fb24310aea4bad8e69fec2094f490` |

## Reproduction and artifacts

Exact cwd, commands, phase results, initial/final SHA256 and installed versions: execution-receipt.json. Test commands use the existing .venv, an empty environment except explicit PATH/PYTHON flags, -B/PYTHONDONTWRITEBYTECODE, disabled third-party pytest autoload, no cacheprovider, and basetemp exclusively under this report directory. Socket connect, DNS and real AsyncHTTPTransport requests are forbidden by test fixtures.

Artifacts: REPORT.md; execution-receipt.json; owned-files.patch; agent_runtime.before.py; agent_runtime.final.py; test_agent_runtime.before.py; test_agent_runtime.final.py; sdk-first.txt; sdk-expanded.txt; sdk-final.txt; review-r1.txt; ruff-check.txt; ruff-format.txt; ruff-check-no-cache.txt; ruff-format-no-cache.txt. pytest-* directories contain temporary fixture output only.

Not run: full repository suite, PostgreSQL integration, real providers, browser/API/stream acceptance. No Git/BM/config/dependency operations or other repository source edits. Scope caveat: initial Ruff commands omitted --no-cache and may have refreshed entries in the pre-existing ignored shared .ruff_cache. No cache baseline was captured, so shared cache was left intact to avoid deleting concurrent work. Final lint/format verification uses --no-cache and passes; see ruff-check-no-cache.txt and ruff-format-no-cache.txt. Baseline snapshots and an owned-files-only patch are preserved here for main/reviewer; no rollback mutation performed.
