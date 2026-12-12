"""Pipe/lifecycle tests need no weights. For an optional macOS offline check, set
WARM_BGE_TEST_ROOT and WARM_BGE_TEST_ASSETS to absolute paths for this test only.
"""

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from vka_core import local_encoding as le
from vka_core import warm_bge as warm

ROOT, ASSETS = Path("/synthetic/model"), Path("/synthetic/manifest.json")
QUERY = ["青岚村的石桥在哪里？"]
VECTOR = [1.0] + [0.0] * (le.DIMENSION - 1)

# Exercise real pipes, process groups and the upstream watchdog without ONNX.
_STUB = """
import json, sys, time
for line in sys.stdin.buffer:
    seq, texts = json.loads(line)
    assert len(texts) == 1
    reply = [seq, 4096, [[1.0] + [0.0] * 1023]]
    {action}
    print(json.dumps(reply), flush=True)
"""


class ContractTests(unittest.TestCase):
    def test_non_macos_never_spawns_or_falls_back(self):
        with (
            patch.object(warm, "sys", SimpleNamespace(platform="linux")),
            patch.object(subprocess, "Popen") as launch,
        ):
            with self.assertRaises(le.EncodingError):
                warm.WarmBGE(ROOT, ASSETS).start()
            with self.assertRaises(le.EncodingError):
                warm._spawn(ROOT, ASSETS)
            with self.assertRaises(le.EncodingError):
                warm._serve(ROOT, ASSETS)
            launch.assert_not_called()

    def test_sandbox_launch_is_independent_of_cwd_and_parent_environment(self):
        darwin = SimpleNamespace(platform="darwin", executable="/synthetic/python")
        with patch.object(warm, "sys", darwin), patch.object(subprocess, "Popen") as popen:
            warm._spawn(ROOT, ASSETS)
        args, kwargs = popen.call_args
        cmd = args[0]
        self.assertEqual(cmd[:2], ["/usr/bin/sandbox-exec", "-p"])
        self.assertIn("(deny network*)", cmd[2])
        self.assertIn("(deny file-write*)", cmd[2])
        self.assertEqual(
            cmd[3:9], [darwin.executable, "-I", "-B", "-m", "vka_core.warm_bge", "--child"]
        )
        self.assertEqual(cmd[-2:], [str(ROOT), str(ASSETS)])
        self.assertEqual(kwargs["cwd"], "/")
        self.assertTrue(kwargs["close_fds"] and kwargs["start_new_session"])
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(
            set(kwargs["env"]),
            {
                "PATH",
                "LC_CTYPE",
                "HF_HUB_OFFLINE",
                "TRANSFORMERS_OFFLINE",
                "OPENBLAS_NUM_THREADS",
                "TOKENIZERS_PARALLELISM",
            },
        )

    def test_asset_verification_precedes_loading(self):
        from vka_core import embedding_eval as emb
        from vka_core import model_assets

        manifest = dict(
            repo_id=emb.REPO,
            revision=emb.REVISION,
            files=[dict(path="tiny", size=1, sha256="a" * 64)],
        )
        raw = json.dumps(manifest).encode()
        self.enterContext(patch.object(le, "read_json", return_value=(manifest, raw)))
        verify = self.enterContext(patch.object(model_assets, "verify_assets"))
        load = self.enterContext(patch.object(emb, "BgeM3Encoder"))
        with self.assertRaises(le.EncodingError):
            warm._load_encoder(ROOT, ASSETS)
        verify.assert_not_called()
        self.enterContext(patch.object(emb, "ASSETS_SHA256", hashlib.sha256(raw).hexdigest()))
        with patch.object(emb, "REVISION", "b" * 40), self.assertRaises(le.EncodingError):
            warm._load_encoder(ROOT, ASSETS)
        verify.assert_not_called()
        verify.side_effect = ValueError("asset mismatch")
        with self.assertRaises(ValueError):
            warm._load_encoder(ROOT, ASSETS)
        load.assert_not_called()
        verify.side_effect = None
        self.assertIs(warm._load_encoder(ROOT, ASSETS), load.return_value)
        verify.assert_called_with(ROOT, model_assets.AssetManifest.model_validate(manifest))
        load.assert_called_once_with(ROOT)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(warm, "sys", SimpleNamespace(platform="darwin")))
        self.sample = self.enterContext(patch.object(le, "_sample_rss", return_value=4096))
        self.launch = self.enterContext(patch.object(warm, "_spawn", side_effect=self.spawn))
        self.action = "pass"
        self.children = []
        self.stop = threading.Event()
        self.worker = warm.WarmBGE(ROOT, ASSETS)
        self.addCleanup(self.worker.close)

    def spawn(self, root, assets):
        self.assertEqual((root, assets), (ROOT, ASSETS))
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", _STUB.format(action=self.action)],
            start_new_session=True,
            cwd="/",
            env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self.children.append(child)
        return child

    def call(self, texts=QUERY, heartbeat=lambda: True, wall=5, paths=(ROOT, ASSETS)):
        return self.worker(texts, *paths, heartbeat, self.stop, wall_seconds=wall)

    def assert_reaped(self):
        for child in self.children:
            self.assertIsNotNone(child.poll())
            self.assertTrue(child.stdin.closed and child.stdout.closed)

    def test_bad_requests_do_not_launch(self):
        class InvalidPath:
            def __fspath__(self):
                raise RuntimeError("synthetic detail")

        for paths in [
            ("relative", ASSETS),
            (ROOT, "assets"),
            (ROOT, ROOT),
            ("/synthetic/../model", ASSETS),
            (ROOT, "/bad\0name"),
            (None, ASSETS),
            (InvalidPath(), ASSETS),
        ]:
            with (
                self.subTest(paths=paths),
                self.assertRaisesRegex(le.EncodingError, "^encoding_failed$"),
            ):
                warm.WarmBGE(*paths)
        for paths in [(ROOT, "/other"), ("/other", ASSETS), (ASSETS, ROOT)]:
            with self.assertRaises(le.EncodingError):
                self.call(paths=paths)
        for texts in [[], ["a", "b"], "a", [None], [" "], ["\0"], ["\ud800"], ["x" * 257]]:
            with self.assertRaises(le.EncodingError):
                self.call(texts)
        for wall in [0, -1, True, float("nan"), float("inf"), 121, "10"]:
            with self.assertRaises(le.EncodingError):
                self.call(wall=wall)
        with self.assertRaisesRegex(le.EncodingError, "^monitor_failed$"):
            self.call(heartbeat=None)
        self.stop.set()
        with self.assertRaisesRegex(le.EncodingError, "^stopped$"):
            self.call()
        self.launch.assert_not_called()

    def test_reuse_idle_death_and_permanent_close(self):
        self.assertIs(self.worker.start(), self.worker)
        heartbeat = Mock(return_value=True)
        self.assertEqual(self.call(heartbeat=heartbeat), [VECTOR])
        self.assertGreaterEqual(heartbeat.call_count, 2)
        self.assertEqual(self.worker.peak_rss, 4096)
        self.assertEqual(len(self.children), 1)
        child = self.children[0]
        child.kill()
        child.wait(timeout=3)
        self.assertEqual(self.call(), [VECTOR])
        self.assertEqual(len(self.children), 2)
        self.assertTrue(child.stdin.closed and child.stdout.closed)
        self.worker.close()
        self.worker.close()
        self.assert_reaped()
        with self.assertRaisesRegex(le.EncodingError, "^stopped$"):
            self.worker.start()
        self.assertEqual(len(self.children), 2)

    def test_idle_expiry_and_recovery(self):
        with patch.object(warm, "_IDLE_SECONDS", 0.05):
            self.call()
        timer = self.worker._timer
        if timer is not None:
            timer.join(timeout=3)
        self.assert_reaped()
        self.assertEqual(self.call(), [VECTOR])
        self.assertEqual(len(self.children), 2)

    def test_delayed_old_timer_cannot_retire_new_idle_period(self):
        entered, release = threading.Event(), threading.Event()
        expire = self.worker._expire

        def delayed():
            entered.set()
            release.wait(5)
            expire()

        with (
            patch.object(warm, "_IDLE_SECONDS", 0.01),
            patch.object(self.worker, "_expire", delayed),
        ):
            self.call()
        timer = self.worker._timer
        try:
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.call(), [VECTOR])
        finally:
            release.set()
            timer.join(timeout=3)
        self.assertFalse(timer.is_alive())
        self.assertEqual(self.call(), [VECTOR])
        self.assertEqual(len(self.children), 1)

    def test_no_retry_when_child_exits_mid_query(self):
        self.action = "sys.exit(0)"
        with self.assertRaisesRegex(le.EncodingError, "^encoding_failed$"):
            self.call()
        self.assertEqual(len(self.children), 1)
        self.assert_reaped()
        self.action = "pass"
        self.assertEqual(self.call(), [VECTOR])
        self.assertEqual(len(self.children), 2)

    def test_reject_untrusted_output(self):
        for action, code in [
            ("reply[0] -= 1", "encoding_failed"),
            ("reply[1] = True", "monitor_failed"),
            ("reply[1] = 2**33", "resource_limit"),
            ("reply[2] = []", "encoding_failed"),
            ("reply[2][0].pop()", "encoding_failed"),
            ("reply[2][0][0] = 2", "encoding_failed"),
            ("reply[2][0][0] = float('nan')", "encoding_failed"),
            ("reply[2][0][0] = True", "encoding_failed"),
            ("reply = 'x' * 2200000", "encoding_failed"),
            ("print('invalid', flush=True)", "encoding_failed"),
        ]:
            with self.subTest(action=action):
                self.action = action
                with self.assertRaisesRegex(le.EncodingError, f"^{code}$"):
                    self.call()
                self.assert_reaped()

    def test_timeout_during_partial_frame(self):
        self.action = "print('[', end='', flush=True); time.sleep(60)"
        with self.assertRaisesRegex(le.EncodingError, "^resource_limit$"):
            self.call(wall=0.2)
        self.assert_reaped()

    def test_watchdog_reaps_even_while_heartbeat_blocks(self):
        self.action = "time.sleep(60)"
        observed = []

        def slow():
            observed.append(self.children[-1].wait(timeout=3))
            return True

        with self.assertRaisesRegex(le.EncodingError, "^resource_limit$"):
            self.call(heartbeat=slow, wall=0.2)
        self.assertTrue(observed and observed[0] < 0)
        self.assert_reaped()

    def test_stop_and_heartbeat_failures(self):
        for callback, code in [
            (lambda: False, "lease_lost"),
            (Mock(side_effect=OSError("synthetic detail")), "monitor_failed"),
            (self.stop.set, "stopped"),
        ]:
            with self.assertRaisesRegex(le.EncodingError, f"^{code}$"):
                self.call(heartbeat=callback)
            self.assert_reaped()

    def test_close_during_blocked_heartbeat(self):
        entered = threading.Event()
        status = []

        def heartbeat():
            entered.set()
            status.append(self.children[0].wait(timeout=3))
            return True

        closer = threading.Thread(target=lambda: entered.wait(3) and self.worker.close())
        closer.start()
        try:
            with self.assertRaisesRegex(le.EncodingError, "^stopped$"):
                self.call(heartbeat=heartbeat)
        finally:
            closer.join(timeout=3)
        self.assertFalse(closer.is_alive())
        self.assertTrue(status and status[0] < 0)
        self.assert_reaped()

    def test_busy_and_close_from_final_heartbeat(self):
        calls = []

        def check():
            calls.append(True)
            if len(calls) == 2:
                with self.assertRaisesRegex(le.EncodingError, "^resource_limit$"):
                    self.call()
                self.worker.close()
            return True

        with self.assertRaisesRegex(le.EncodingError, "^stopped$"):
            self.call(heartbeat=check)
        self.assert_reaped()
        self.assertEqual(len(self.children), 1)

    def test_rss_and_monitor_errors(self):
        self.action = "time.sleep(60)"
        self.sample.return_value = le.MAX_RSS_BYTES + 1
        with self.assertRaisesRegex(le.EncodingError, "^resource_limit$"):
            self.call()
        self.sample.side_effect = le.EncodingError("monitor_failed")
        with self.assertRaisesRegex(le.EncodingError, "^monitor_failed$"):
            self.call()
        self.assert_reaped()

    def test_launch_error_is_static_and_recoverable(self):
        self.launch.side_effect = OSError("synthetic detail")
        with self.assertRaisesRegex(le.EncodingError, "^encoding_failed$"):
            self.call()
        self.launch.side_effect = self.spawn
        self.assertEqual(self.call(), [VECTOR])

    def test_reaper_exception_closes_both_pipes_and_hides_details(self):
        self.call()
        reap = le._reap_child

        def failed(*args, **kwargs):
            reap(*args, **kwargs)
            raise OSError("synthetic detail")

        with (
            patch.object(le, "_reap_child", failed),
            self.assertRaisesRegex(le.EncodingError, "^monitor_failed$"),
        ):
            self.worker.close()
        self.worker.close()
        self.assert_reaped()


@unittest.skipUnless(sys.platform == "darwin", "macOS sandbox required")
class OfflineWeightsTest(unittest.TestCase):
    def test_real_cold_and_warm(self):
        root = os.environ.get("WARM_BGE_TEST_ROOT")
        assets = os.environ.get("WARM_BGE_TEST_ASSETS")
        if not root and not assets:
            self.skipTest("explicit offline model paths not provided")
        self.assertTrue(root and assets)
        worker = warm.WarmBGE(Path(root), Path(assets))
        self.addCleanup(worker.close)

        def query():
            return worker(QUERY, root, assets, lambda: True, threading.Event())[0]

        start = time.monotonic()
        cold = query()
        loaded = time.monotonic()
        child = worker._child
        warm_vector = query()
        end = time.monotonic()
        self.assertIs(worker._child, child)
        delta = max(abs(a - b) for a, b in zip(cold, warm_vector, strict=True))
        self.assertLessEqual(delta, 1e-7)
        self.assertLessEqual(worker.peak_rss, le.MAX_RSS_BYTES)
        worker.close()
        self.assertIsNotNone(child.poll())
        print(
            f"cold={loaded - start:.3f}s warm={end - loaded:.3f}s "
            f"peak={worker.peak_rss / 2**20:.1f}MiB max_delta={delta:.3g}"
        )
