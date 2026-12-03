import hashlib
from types import SimpleNamespace

import pytest

from scripts import quantize_bge_m3_int8 as quant


def test_digest_file_returns_exact_size_and_hash(tmp_path):
    path = tmp_path / "asset.onnx"
    path.write_bytes(b"small deterministic fixture")
    size, sha256 = quant.digest_file(path)
    assert size == path.stat().st_size
    assert sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_digest_file_rejects_empty_and_oversized_files(tmp_path, monkeypatch):
    empty = tmp_path / "empty.onnx"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        quant.digest_file(empty)

    oversized = tmp_path / "oversized.onnx"
    oversized.write_bytes(b"123")
    monkeypatch.setattr(quant, "MAX_ASSET_BYTES", 2)
    with pytest.raises(ValueError, match="byte limit"):
        quant.digest_file(oversized)


def test_quantizer_limits_match_reviewed_disk_and_memory_budget():
    assert quant.MAX_RSS_BYTES == 4 * 1024**3
    assert quant.MIN_FREE_BYTES == 5 * 1024**3
    assert quant.PRE_QUANTIZATION_FREE_BYTES == 9 * 1024**3


def test_quantizer_rejects_aggregate_output_over_two_gibibytes(monkeypatch):
    monkeypatch.setattr(quant, "MAX_TOTAL_ASSET_BYTES", 5)
    files = [SimpleNamespace(size=3), SimpleNamespace(size=3)]
    with pytest.raises(ValueError, match="total byte limit"):
        quant.validate_candidate_asset_total(files)


def test_run_quantizer_stops_when_disk_reserve_is_breached(tmp_path, monkeypatch):
    class Child:
        pid = 123
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    child = Child()
    usage = SimpleNamespace(free=quant.MIN_FREE_BYTES - 1)
    monkeypatch.setattr(quant.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(quant.shutil, "disk_usage", lambda _path: usage)
    monkeypatch.setattr(
        quant,
        "process_rss",
        lambda _pid: pytest.fail("RSS sampling must not continue after disk breach"),
    )

    with pytest.raises(ValueError, match="disk_reserve_breached"):
        quant.run_quantizer(tmp_path / "source.onnx", tmp_path / "candidate.onnx")

    assert child.returncode == -15


def test_run_quantizer_does_not_start_child_if_initial_disk_read_fails(tmp_path, monkeypatch):
    def fail_disk_read(_path):
        raise OSError("disk usage unavailable")

    monkeypatch.setattr(quant.shutil, "disk_usage", fail_disk_read)
    monkeypatch.setattr(
        quant.subprocess,
        "Popen",
        lambda *args, **kwargs: pytest.fail("quantizer child must not start"),
    )

    with pytest.raises(OSError, match="disk usage unavailable"):
        quant.run_quantizer(tmp_path / "source.onnx", tmp_path / "candidate.onnx")
