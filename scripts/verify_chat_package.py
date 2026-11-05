"""Verify the DEV013 wheel in an isolated environment; no provider calls."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--report", type=Path, required=True)
args = parser.parse_args()
if (
    not args.report.is_absolute()
    or args.report.exists()
    or args.report.is_symlink()
    or not args.report.parent.is_dir()
):
    parser.error("report must be a new absolute path with an existing parent")
wheel = repo / "dist/voice_knowledge_assistant-0.14.0-py3-none-any.whl"
env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
env["PYTHONNOUSERSITE"] = "1"
env["PYTHONDONTWRITEBYTECODE"] = "1"
env["UV_OFFLINE"] = "1"
env["UV_CACHE_DIR"] = str(Path.home() / ".cache/uv")
with tempfile.TemporaryDirectory(prefix="vka-dev013-package-", dir="/private/tmp") as directory:
    root = Path(directory)
    py = root / "venv/bin/python"
    requirements = root / "requirements.txt"
    subprocess.run(
        [
            "uv",
            "export",
            "--frozen",
            "--no-dev",
            "--no-emit-project",
            "--no-hashes",
            "--output-file",
            str(requirements),
        ],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["uv", "venv", str(root / "venv"), "--python", str(repo / ".venv/bin/python")],
        env=env,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(py),
            "--offline",
            "-r",
            str(requirements),
            str(wheel),
        ],
        env=env,
        check=True,
    )
    script = """
import importlib.util, json, hashlib
from importlib import metadata
import sys
from pathlib import Path
import vka_core, vka_api, vka_worker
from vka_api.main import create_app
from vka_core.config import Settings

app = create_app(
    Settings(
        api_imports_enabled=True,
        api_search_enabled=True,
        api_workspace_enabled=True,
        web_dist="/missing-dist",
        search_model_root="/missing-model",
        search_assets="/missing-assets.json",
        search_retrieval_mode="hybrid",
        search_cache_enabled=True,
        search_cache_socket="/private/tmp/unused-redis/sock",
        api_token="synthetic-package-token_1234567890",
        database_url="host=/private/tmp/unused user=test dbname=test",
    )
)
assert len([p for p in app.openapi()["paths"] if p.startswith("/v1/")]) == 8
roots = {m.__name__: Path(m.__file__).resolve().parent for m in (vka_core, vka_api, vka_worker)}
assert all(path.is_relative_to(Path(sys.prefix).resolve()) for path in roots.values())
assert metadata.version("voice-knowledge-assistant") == "0.14.0"
assert all(
    importlib.util.find_spec(name) is None
    for name in ["pytest", "numpy", "onnxruntime", "tokenizers"]
)
print(
    json.dumps(
        {
            name + "/" + str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for name, root in roots.items()
            for p in root.rglob("*")
            if p.suffix in (".py", ".sql")
        }
    )
)
"""
    hashes = json.loads(
        subprocess.check_output([str(py), "-I", "-c", script], cwd=root, env=env, text=True)
    )
    expected = {
        name + "/" + str(p.relative_to(repo / relative)): hashlib.sha256(p.read_bytes()).hexdigest()
        for name, relative in [
            ("vka_core", "packages/core/vka_core"),
            ("vka_api", "apps/api/vka_api"),
            ("vka_worker", "apps/worker/vka_worker"),
        ]
        for p in (repo / relative).rglob("*")
        if p.suffix in (".py", ".sql")
    }
    if hashes != expected:
        raise RuntimeError("installed source mismatch")
    entries = [
        "vka-worker",
        "vka-queue",
        "vka-import-text",
        "vka-eval",
        "vka-embedding-eval",
        "vka-vectors",
        "vka-index",
        "vka-import-jobs",
        "vka-chat",
        "vka-billing",
    ]
    for name in entries:
        result = subprocess.run(
            [str(root / "venv/bin" / name), "--help"],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        print(name + " help passed", flush=True)
    subprocess.run(
        [str(root / "venv/bin/vka-worker"), "--once"],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        timeout=30,
    )
    subprocess.run(
        [str(py), str(repo / "scripts/smoke_backend.py")],
        cwd=root,
        env=env,
        check=True,
        capture_output=True,
        timeout=20,
    )
    report = {
        "api_loopback_shutdown": True,
        "status": "passed",
        "package": "0.14.0",
        "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "installed_resource_hashes": hashes,
        "no_dev_or_embedding_dependencies": True,
        "enabled_api_factory_and_openapi": True,
        "isolated_import_origins_verified": True,
        "entrypoint_help": entries,
        "offline_worker_once": True,
    }
    with args.report.open("x") as output:
        output.write(json.dumps(report, indent=2) + "\n")
    print(
        "PASS: isolated 0.14.0 wheel, all core resources and 10 CLI help entries "
        "plus API loopback/shutdown; no dev/embedding dependencies"
    )
