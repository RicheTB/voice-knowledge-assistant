#!/bin/sh
# Repository-local launcher; no installation, network, token handling, or shell eval.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 2
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  printf '%s\n' '本仓库缺少 .venv/bin/python。请先按 docs/LOCAL-RUNBOOK.md 准备环境；不会自动安装。' >&2
  exit 2
fi
exec "$ROOT/.venv/bin/python" -I "$ROOT/scripts/try_mvp.py" "$@"
