#!/bin/sh
# Prepare only repository-local dependencies and the synthetic frontend build.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 2
PYTHON=$(command -v python3.11) || {
  printf '%s\n' '缺少 Python 3.11；请按 docs/FIRST-TRIAL.md 准备系统前置。不会自动安装系统软件。' >&2
  exit 2
}
exec "$PYTHON" -I "$ROOT/scripts/prepare_trial.py"
