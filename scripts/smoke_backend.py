"""Real loopback HTTP and installed CLI smoke, with isolated configuration."""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


def main() -> None:
    scripts = Path(sys.executable).parent
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("VKA_")}
    env.pop("PYTHONPATH", None)
    env.update(VKA_APP_ENV="test", VKA_API_PORT=str(port), VKA_LOG_LEVEL="INFO")
    # Bypass inherited proxy settings; every request is loopback-only.
    client = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix="vka-smoke-") as cwd:
        worker = subprocess.run(
            [str(scripts / "vka-worker"), "--once"],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert worker.returncode == 0, worker.stderr
        assert "queue=not_configured" in worker.stderr
        with tempfile.TemporaryFile() as logs:
            process = subprocess.Popen(
                [str(scripts / "vka-api")], cwd=cwd, env=env, stdout=logs, stderr=logs
            )
            try:
                deadline = time.monotonic() + 10
                while True:
                    assert process.poll() is None, "API exited before readiness"
                    try:
                        with client.open(f"http://127.0.0.1:{port}/health/ready", timeout=1) as r:
                            ready = json.load(r)
                        break
                    except (URLError, TimeoutError):
                        if time.monotonic() >= deadline:
                            raise AssertionError("API startup timed out") from None
                        time.sleep(0.05)
                assert ready["status"] == "ready"
                assert ready["scope"] == "offline_foundation"
                assert ready["product_ready"] is False
                assert ready["dependencies"]["queue"] == "not_configured"
                with client.open(f"http://127.0.0.1:{port}/health/live", timeout=1) as r:
                    assert json.load(r)["status"] == "alive"
                process.terminate()
                # Uvicorn restores and re-raises SIGTERM after completing lifespan shutdown.
                code = process.wait(timeout=5)
                logs.seek(0)
                output = logs.read().decode("utf-8", errors="replace")
                assert code in (0, -signal.SIGTERM), (code, output)
                assert "Application shutdown complete" in output, output
                assert "Finished server process" in output, output
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
    print("PASS: installed Worker --once, API live/ready over HTTP, API graceful shutdown")


if __name__ == "__main__":
    main()
