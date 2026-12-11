#!/bin/sh
set -eu
cd "$HOME/Library/Application Support/Zhixu/0.41.0-rc2"
echo '知序 · 本机版 0.41.0 RC2'
echo '出现 serving 后，打开 http://127.0.0.1:18732/app/'
echo '在访达中打开同目录的「查看登录文件.command」，仅将 api-token 文件内容填入本机页面。'
echo '结束时在本窗口按 Control+C，等待 stopped 后关闭。'
exec .venv/bin/python -I scripts/local_mvp.py run --root "$HOME/Library/Application Support/Zhixu/Data"
