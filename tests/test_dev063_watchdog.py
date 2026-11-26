import json
import sys

import pytest

from scripts import benchmark_bge_m3
from scripts.watch_dev063_candidate import result_peak_rss


def test_watchdog_requires_an_integer_high_water_rss_receipt(tmp_path):
    receipt = tmp_path / "result.json"
    receipt.write_text(json.dumps({"measurement": {"peak_rss_bytes": 123}}))
    assert result_peak_rss(receipt) == 123

    receipt.write_text(json.dumps({"measurement": {"peak_rss_bytes": None}}))
    assert result_peak_rss(receipt) is None

    receipt.write_text(json.dumps({"measurement": {"peak_rss_bytes": True}}))
    assert result_peak_rss(receipt) is None

    receipt.write_text("not json")
    assert result_peak_rss(receipt) is None


def test_legacy_bge_m3_watchdog_rejects_int8_without_disk_guard(monkeypatch, tmp_path):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark_bge_m3.py",
            "--precision",
            "int8",
            "--output",
            str(tmp_path / "result.json"),
            "--watch-output",
            str(tmp_path / "watch.json"),
        ],
    )

    with pytest.raises(SystemExit) as exc:
        benchmark_bge_m3.main()

    assert exc.value.code == 2
