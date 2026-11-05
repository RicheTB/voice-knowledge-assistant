#!/bin/sh
# Explicit retained synthetic workspace; arguments override the default invocation.
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 2
if [ ! -x "$ROOT/.venv/bin/python" ]; then
  printf '%s\n' '本仓库缺少 .venv/bin/python。请先按 docs/LOCAL-RUNBOOK.md 准备环境；不会自动安装。' >&2
  exit 2
fi
if [ "$#" -gt 0 ]; then
  exec "$ROOT/.venv/bin/python" -I "$ROOT/scripts/try_mvp.py" "$@"
fi
WORKSPACE="$HOME/Library/Application Support/VKA-Synthetic"
if [ ! -e "$WORKSPACE" ] && [ ! -L "$WORKSPACE" ]; then
  exec "$ROOT/.venv/bin/python" -I "$ROOT/scripts/try_mvp.py" --workspace "$WORKSPACE" --create-workspace
fi
exec "$ROOT/.venv/bin/python" -I "$ROOT/scripts/try_mvp.py" --workspace "$WORKSPACE"
