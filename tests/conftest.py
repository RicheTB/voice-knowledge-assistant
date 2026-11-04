"""Tests do not inherit developer settings or load private project .env files."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch, tmp_path):
    for key in os.environ:
        if key.upper().startswith("VKA_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
