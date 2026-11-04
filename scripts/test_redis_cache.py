"""Run independent real Redis checks on one owned, ephemeral Unix socket."""

import os
import subprocess
import sys
from pathlib import Path

from redis_scratch import owned_redis

ROOT = Path(__file__).resolve().parents[1]


def main():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VKA_", "PG"))}
    with owned_redis() as instance:
        env["PGTEST_REDIS_SOCKET"] = str(instance.socket_path)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "tests/integration/test_cache_independent_redis.py",
                "-ra",
            ],
            cwd=ROOT,
            env=env,
            timeout=30,
        )
        if result.returncode:
            return result.returncode
    print("PASS: owned Redis stopped and scratch cleaned")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
