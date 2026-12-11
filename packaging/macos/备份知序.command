#!/bin/sh
set -eu
umask 077
base="$HOME/Library/Application Support/Zhixu"
cd "$base/0.41.0-rc2"
destination="$base/Backup-$(date +%Y%m%d-%H%M%S)"
echo '请先正常停止知序。备份包含资料正文和对话，请仅保存在私人目录。'
.venv/bin/python -I scripts/local_mvp.py backup --root "$base/Data" --output "$destination"
echo "已保存至 $destination"
