import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import benchmark_bge_m3
from scripts.watch_dev063_candidate import build_int8_command, main, result_peak_rss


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


def test_int8_watchdog_uses_explicit_dataset_without_changing_asset_binding(tmp_path):
    dataset = tmp_path / "dataset.json"
    assets = tmp_path / "assets.json"
    model_root = tmp_path / "model"
    output = tmp_path / "result.json"
    command = build_int8_command(dataset, assets, model_root, output)

    assert command[command.index("--dataset") + 1] == str(dataset.absolute())
    assert command[command.index("--assets") + 1] == str(assets.absolute())
    assert command[command.index("--model-root") + 1] == str(model_root.absolute())
    assert command[command.index("--output") + 1] == str(output.absolute())
    assert command[command.index("--expected-assets-sha256") + 1] == (
        "2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783"
    )


def test_small_reranker_watchdog_forwards_frozen_dataset_and_offline_mode(
    monkeypatch, tmp_path
):
    import scripts.watch_dev063_candidate as watchdog

    output = tmp_path / "result.json"
    watch_output = tmp_path / "watch.json"
    captured = {}

    class CompletedChild:
        returncode = 0

        def poll(self):
            return self.returncode

        def __init__(self, command, **kwargs):
            captured["command"] = command
            captured["env"] = kwargs["env"]
            Path(command[command.index("--output") + 1]).write_text(
                json.dumps({"measurement": {"peak_rss_bytes": 1024}}),
                encoding="utf-8",
            )

    monkeypatch.setattr(watchdog.subprocess, "Popen", CompletedChild)
    monkeypatch.setattr(
        watchdog.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=20 * 1024**3),
    )
    assert main(
        [
            "--candidate-dataset",
            "v4",
            "--output",
            str(output),
            "--watch-output",
            str(watch_output),
        ]
    ) == 0

    command = captured["command"]
    assert command[command.index("--dataset") + 1] == "v4"
    assert captured["env"]["HF_HUB_OFFLINE"] == "1"
    assert captured["env"]["TRANSFORMERS_OFFLINE"] == "1"
    import_path = captured["env"]["PYTHONPATH"].split(watchdog.os.pathsep)
    assert str(watchdog.ROOT) in import_path
    assert str(watchdog.ROOT / "packages/core") in import_path
    receipt = json.loads(watch_output.read_text(encoding="utf-8"))
    assert receipt["candidate_dataset"] == "v4"
    assert receipt["output_complete"] is True


@pytest.mark.parametrize("explicit_dataset", [False, True])
def test_int8_watchdog_cli_forwards_explicit_or_default_dataset(
    monkeypatch, tmp_path, explicit_dataset
):
    import scripts.watch_dev063_candidate as watchdog

    output = tmp_path / "result.json"
    watch_output = tmp_path / "watch.json"
    dataset = tmp_path / "dataset.json"
    dataset.write_text("{}", encoding="utf-8")
    captured = {}

    class CompletedChild:
        returncode = 0

        def poll(self):
            return self.returncode

        def __init__(self, command, **kwargs):
            captured["command"] = command
            captured["env"] = kwargs["env"]
            Path(command[command.index("--output") + 1]).write_text(
                json.dumps({"measurement": {"peak_rss_bytes": 1024}}),
                encoding="utf-8",
            )

    monkeypatch.setattr(watchdog.subprocess, "Popen", CompletedChild)
    monkeypatch.setattr(
        watchdog.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=20 * 1024**3),
    )
    argv = [
        "--bge-m3-int8",
        "--model-root",
        str(tmp_path / "model"),
        "--assets",
        str(tmp_path / "assets.json"),
        "--output",
        str(output),
        "--watch-output",
        str(watch_output),
    ]
    if explicit_dataset:
        argv.extend(("--dataset", str(dataset)))

    assert main(argv) == 0
    command = captured["command"]
    selected_dataset = Path(command[command.index("--dataset") + 1])
    expected_dataset = (
        dataset if explicit_dataset else watchdog.ROOT / "evals/chinese-smoke-v3/dataset.json"
    )
    assert selected_dataset == expected_dataset.absolute()
    assert command[command.index("--profile-id") + 1] == ("bge-m3-5617a9f-onnx-int8-cpu-dev063")
    assert command[command.index("--precision") + 1] == "int8"
    assert command[command.index("--expected-assets-sha256") + 1] == (
        "2de903160eef39d0cf80f0e873752e175db958206487a2d01623f9450fcc7783"
    )
    assert captured["env"]["HF_HUB_OFFLINE"] == "1"
    assert captured["env"]["TRANSFORMERS_OFFLINE"] == "1"
    assert json.loads(watch_output.read_text(encoding="utf-8"))["output_complete"] is True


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
