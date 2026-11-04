"""A disposable, nonpersistent Redis process; never discover or alter a service."""

import os
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


class _OwnedRedis:
    def __init__(self, root: Path, binary: str):
        self._root = root
        self._binary = binary
        self._child = None
        self.socket_path = root / "redis.sock"

    def _private_root(self):
        info = self._root.lstat()
        return (
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o700
        )

    def _private_socket(self):
        try:
            info = self.socket_path.lstat()
        except FileNotFoundError:
            return False
        return (
            stat.S_ISSOCK(info.st_mode)
            and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600
        )

    def start(self):
        """Start/restart only our foreground child, with TCP and persistence disabled."""
        if self._child is not None and self._child.poll() is None:
            return
        if self._child is not None:
            self.stop()
        if not self._private_root():
            raise RuntimeError("owned Redis directory is not private")
        # Only an owned stale socket may be removed before a fresh child starts.
        try:
            self.socket_path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not self._private_socket():
                raise RuntimeError("owned Redis socket is not private")
            self.socket_path.unlink()
        command = [
            self._binary,
            "--port",
            "0",
            "--unixsocket",
            str(self.socket_path),
            "--unixsocketperm",
            "600",
            "--save",
            "",
            "--appendonly",
            "no",
            "--maxmemory",
            "16mb",
            "--maxmemory-policy",
            "allkeys-lru",
            "--dir",
            str(self._root),
            "--daemonize",
            "no",
            "--logfile",
            "",
            "--pidfile",
            str(self._root / "redis.pid"),
        ]
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith(("VKA_", "PG", "REDIS"))
        }
        try:
            self._child = subprocess.Popen(
                command,
                cwd=self._root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._wait_ready()
        except BaseException:
            self.stop()
            raise RuntimeError("owned Redis failed to start") from None

    def _wait_ready(self):
        import redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry

        client = redis.Redis(
            unix_socket_path=str(self.socket_path),
            socket_timeout=0.2,
            socket_connect_timeout=0.2,
            max_connections=1,
            protocol=2,
            retry=Retry(NoBackoff(), 0),
            retry_on_timeout=False,
            retry_on_error=[],
            health_check_interval=0,
        )
        try:
            deadline = time.monotonic() + 10
            while self._child.poll() is None and time.monotonic() < deadline:
                if self._private_socket():
                    try:
                        if client.ping() is True:
                            return
                    except redis.RedisError:
                        pass
                time.sleep(0.05)
            raise RuntimeError("owned Redis readiness failed")
        finally:
            client.close()

    def stop(self):
        """Boundedly reap only the Popen we created, leaving the directory on failure."""
        child = self._child
        if child is None:
            return
        try:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        except Exception:
            raise RuntimeError("owned Redis stop failed; scratch retained") from None
        self._child = None


@contextmanager
def owned_redis():
    """Yield socket_path/stop()/start() for one fresh /private/tmp/vka-redis-* root.

    The installed PATH binary is invoked without a config file. Normal cleanup
    removes only our fresh root, after our child has been reaped. Stop failure
    retains the scratch directory rather than deleting an active service's files.
    """
    binary = shutil.which("redis-server")
    if binary is None:
        raise RuntimeError("installed redis-server is required")
    root = Path(tempfile.mkdtemp(prefix="vka-redis-", dir="/private/tmp"))
    owner = _OwnedRedis(root, binary)
    try:
        root.chmod(0o700)
        owner.start()
        yield owner
    finally:
        owner.stop()
        shutil.rmtree(root)
