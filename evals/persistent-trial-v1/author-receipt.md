# DEV-030 author receipt

Scope: entry points, banner, wrapper and offline tests only. Shared fixture/lifecycle integration and actual persistent PostgreSQL verification belong to the main implementer. No service, model, network, dependency installation, Git or Basic Memory operation was performed. The pre-existing preflight still reads the installed PostgreSQL tool version and extension location; it does not initialize or start a server. Tests replace preflight and exercise the shell wrapper using a stub executable.

Files written and SHA-256 (final contents):

- `scripts/try_mvp.py`: `d20433512d416466dc8a81251f93f591656f1f3df175a7d7e230510fb051e614`
- `scripts/trial_support.py`: `579867046895aa93d14963dc5ed759dcba0cd975988edd71e3f3713e924c3899`
- `打开保留模拟试用.command`: `df117af8d1a9ac7653671007204dff79e260161d1231c7cfe29ecf5bc5b3fe86` (executable)
- `tests/test_persistent_trial_entry.py`: `70bc34f6ece2c5550b80f72defe585c4975f9e230ae4b8201223d4bd3383f0b5`
- `evals/persistent-trial-v1/author-receipt.md`: this receipt.

Verification from repository root:

- `.venv/bin/python -m pytest -q tests/test_persistent_trial_entry.py tests/test_trial_launcher.py tests/test_trial_preflight.py tests/test_trial_support.py` — 45 passed in 1.23s, offline.
- `.venv/bin/ruff check scripts/try_mvp.py scripts/trial_support.py tests/test_persistent_trial_entry.py` — passed. Two earlier checks failed on E501 in `trial_support.py`; split string literals corrected it.
- `.venv/bin/ruff format --check scripts/try_mvp.py scripts/trial_support.py tests/test_persistent_trial_entry.py` — passed, 3 files formatted.
- `shasum -a 256 scripts/try_mvp.py scripts/trial_support.py '打开保留模拟试用.command' tests/test_persistent_trial_entry.py` — hashes above.

Persistent fixture flag acceptance, lifecycle invariants, and actual two-start retention are pending main integration and independent review; no claim of end-to-end acceptance is made here.
