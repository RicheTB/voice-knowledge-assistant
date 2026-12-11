#!/bin/sh
set -eu
umask 077
cd "$HOME/Library/Application Support/Zhixu/0.41.0-rc2"
exec .venv/bin/python -IB scripts/configure_chat.py
