"""Exercise installed TXT and evaluation CLIs with synthetic files, never private data."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    bins = Path(sys.executable).parent
    with tempfile.TemporaryDirectory(prefix="vka-retrieval-") as folder:
        root = Path(folder)
        source = root / "input.txt"
        source.write_bytes("\ufeff演练设备 READY。\r\n故障时停止采样。".encode("utf-8"))
        manifest = root / "manifest.json"
        result = subprocess.run(
            [
                str(bins / "vka-import-text"),
                "--input",
                str(source),
                "--source-id",
                "demo-v1",
                "--output",
                str(manifest),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        data = json.loads(manifest.read_text())
        assert data["normalized_text"] == "演练设备 READY。\n故障时停止采样。"
        assert data["chunks"][0]["text"] == data["normalized_text"]
        dataset = ROOT / "evals/chinese-smoke-v3/dataset.json"
        report = root / "report.json"
        result = subprocess.run(
            [
                str(bins / "vka-eval"),
                "--dataset",
                str(dataset),
                "--baseline",
                "--output",
                str(report),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        artifact = json.loads(report.read_text())
        assert artifact["report"]["screen"]["model_approval"] is False
        run = root / "run.json"
        run.write_text(json.dumps(artifact["run"]))
        rescored = root / "rescored.json"
        result = subprocess.run(
            [
                str(bins / "vka-eval"),
                "--dataset",
                str(dataset),
                "--run",
                str(run),
                "--output",
                str(rescored),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        assert json.loads(rescored.read_text())["report"] == artifact["report"]
    print("PASS: installed TXT import, baseline run and exact re-scoring; synthetic only")


if __name__ == "__main__":
    main()
