"""Disposable browser fixture: real PG/API/UI, synthetic vectors and SDK transport.

No actual provider or model quality claim. No real key is accepted. The owned
private cluster is stopped on exit. stdin: status, restart, slow, timeout, normal,
abstained (contradictory synthetic refusal), empty (no search candidates), stop.
Explicit --trial instead enables temporary user walkthrough with automatic jobs,
an unavoidable synthetic-data banner, and only status/stop console commands.
"""

import argparse
import asyncio
import importlib.util
import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import uvicorn
from vka_api.main import create_app
from vka_core import source_worker
from vka_core.agent_runtime import AgentRuntime
from vka_core.billing import BillingRepository
from vka_core.chat_store import ChatRepository
from vka_core.config import Settings
from vka_core.import_jobs import documents_from_bytes
from vka_core.source_jobs import SourceRepository
from vka_core.workspace import WorkspaceRepository


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-dist", required=True, type=Path)
    parser.add_argument(
        "--trial",
        action="store_true",
        help="Explicit temporary synthetic trial with automatic jobs",
    )
    parser.add_argument(
        "--supplements", action="store_true", help="Enable synthetic source fixture"
    )
    parser.add_argument(
        "--removals",
        action="store_true",
        help="Seed two synthetic sources and enable index command",
    )
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--create-workspace", action="store_true")
    args = parser.parse_args()
    if args.workspace is not None and not args.trial:
        parser.error("workspace requires explicit trial mode")
    if args.create_workspace and args.workspace is None:
        parser.error("create-workspace requires workspace")
    # This fixture owns its DSN and supplier substitutes. libpq reads PGHOSTADDR,
    # PGSERVICE and credentials independently of Settings, so isolate it too.
    for key in list(os.environ):
        if key.upper().startswith(("PG", "VKA_")):
            os.environ.pop(key, None)
    if args.trial and (args.removals or args.supplements):
        parser.error("trial is a separate mode; do not combine fixture flags")
    trial = None
    if args.trial:
        helper = Path(__file__).with_name("trial_support.py")
        spec = importlib.util.spec_from_file_location("vka_synthetic_trial", helper)
        trial = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(trial)
        args.supplements = True
    if not args.web_dist.is_absolute() or not (args.web_dist / "index.html").is_file():
        parser.error("explicit existing build required")
    if args.workspace is not None:
        helper = Path(__file__).with_name("trial_workspace.py")
        spec = importlib.util.spec_from_file_location("vka_retained_trial", helper)
        retained = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(retained)
        os.umask(0o077)
        try:
            with retained.workspace(
                args.workspace,
                args.web_dist,
                create=args.create_workspace,
                prepare_web=trial.prepare_web,
            ) as session:
                run(args, trial, session=session, retained=retained)
        except retained.local.LocalError as exc:
            print(json.dumps({"error": str(exc), "workspace_preserved": True}), flush=True)
            raise SystemExit(2) from None
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            print(
                '{"error":"retained_trial_failed_check_owned_workspace","workspace_preserved":true}',
                flush=True,
            )
            raise SystemExit(2) from None
        return
    run(args, trial)


def run(args, trial, *, session=None, retained=None):
    bin_dir = Path("/opt/homebrew/opt/postgresql@17/bin")
    if " 17." not in subprocess.check_output([bin_dir / "postgres", "--version"], text=True):
        raise RuntimeError("existing PostgreSQL17 required")
    root = session.root if session else Path(tempfile.mkdtemp(prefix="vka-pg-", dir="/private/tmp"))
    root.chmod(0o700)
    data, pg_socket, log = root / "data", root / "socket", root / "pg.log"
    if session is None:
        pg_socket.mkdir(mode=0o700)
        (root / "DEV002_TEST_CLUSTER").touch(mode=0o600)
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    server = thread = None
    worker_thread = None
    worker_stop = threading.Event()
    control_state = {}
    api_failed = threading.Event()
    api_stop_requested = threading.Event()
    listener = socket.socket()

    def pg(*arguments):
        subprocess.run(
            [bin_dir / "pg_ctl", "-D", data, *arguments],
            env=env,
            check=True,
            capture_output=True,
            timeout=30,
        )

    try:
        if session is None:
            subprocess.run(
                [
                    bin_dir / "initdb",
                    "-D",
                    data,
                    "-U",
                    "vka_test",
                    "-A",
                    "trust",
                    "--no-locale",
                    "-E",
                    "UTF8",
                ],
                env=env,
                check=True,
                capture_output=True,
                timeout=60,
            )
            with (data / "postgresql.conf").open("a") as file:
                file.write(f"\nlisten_addresses=''\nunix_socket_directories='{pg_socket}'\n")
                file.write("unix_socket_permissions=0700\nmax_connections=30\n")
            pg("-l", str(log), "-w", "start")
            dsn = f"host={pg_socket} user=vka_test dbname=postgres connect_timeout=3"
        else:
            dsn = session.dsn
        workspace = WorkspaceRepository(dsn)
        if session is None or session.fresh:
            workspace.migrate()
            workspace.create_topic(
                "fixture",
                "synthetic-chat",
                "青岚资料室 · 模拟试用" if trial else "合成问答验收（不计真实费用）",
            )
            entries = [
                {
                    "source_id": "synthetic-pg",
                    "raw": (trial.SEED if trial else "PostgreSQL用于保存项目资料。").encode(),
                }
            ]
            if args.removals:
                entries.append(
                    {"source_id": "synthetic-redis", "raw": "Redis保存短期查询缓存。".encode()}
                )
            workspace.submit(
                "fixture",
                "synthetic-chat",
                documents_from_bytes(entries),
                "fixture-import",
            )
            claim = workspace.claim_import("fixture-worker")
            workspace.publish(
                claim["id"], claim["lease_token"], [[1.0] + [0.0] * 1023] * len(entries)
            )
            ChatRepository(dsn).migrate()
            BillingRepository(dsn).migrate()
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        port = listener.getsockname()[1]
        token = session.token if session else secrets.token_urlsafe(32)
        settings_type = trial.TrialSettings if trial else Settings
        app = create_app(
            settings_type(
                _env_file=None,
                database_url=dsn,
                api_imports_enabled=True,
                api_search_enabled=True,
                api_workspace_enabled=True,
                api_chat_enabled=True,
                api_sources_enabled=args.supplements,
                api_owner_id="fixture",
                api_token=token,
                api_port=port,
                web_dist=(
                    session.web_dist
                    if session
                    else trial.prepare_web(args.web_dist, root / "web")
                    if trial
                    else args.web_dist
                ),
                search_model_root=root,
                search_assets=root / "synthetic-not-a-model",
                text_model_id="deepseek-flash",
            )
        )
        app.state.search_service.encoder = lambda *a, **kw: [[1.0] + [0.0] * 1023]
        control_state = {"mode": "normal", "calls": 0}
        if trial:
            trial.register_discovery(app)
            control_state["worker_failed"] = False
        original_search = app.state.search_service.search

        def search(*args, **kwargs):
            result = original_search(*args, **kwargs)
            return {**result, "evidence": []} if control_state["mode"] == "empty" else result

        app.state.search_service.search = search

        async def transport(request):
            assert str(request.url) == "https://api.deepseek.com/chat/completions"
            control_state["calls"] += 1
            mode = control_state["mode"]
            await asyncio.sleep(5 if mode == "slow" else 0.15)
            if mode == "timeout":
                raise httpx.ReadTimeout("synthetic fixture timeout")
            bundle = json.loads(json.loads(request.content)["messages"][-1]["content"])
            if trial:
                answer = trial.answer(bundle)
            else:
                ev = bundle["evidence"][0]
                answer = {
                    "status": "answered",
                    "answer": "项目资料由PostgreSQL保存。",
                    "citations": [{"chunk_id": ev["chunk_id"], "quote": "用于保存项目资料"}],
                }
            if mode == "abstained":
                answer = {
                    "status": "insufficient_evidence",
                    "answer": "合成错误断言：资料保存在火星，自动采集已完成。",
                    "citations": [],
                }
            return httpx.Response(
                200,
                json={
                    "id": "synthetic",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(answer, ensure_ascii=False),
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
                },
            )

        app.state.chat_service.runtime = AgentRuntime(
            model_id="deepseek-flash",
            base_url="https://api.deepseek.com",
            api_key="synthetic-not-a-key",
            transport=httpx.MockTransport(transport),
        )
        if args.supplements:
            # Fixture injection only: no product provider selection or network fallback.
            def synthetic_fetch(url, *, allowed_hosts, on_attempt, heartbeat, stop, wall_seconds):
                if url != "https://example.org/hours" or allowed_hosts != ["example.org"]:
                    raise RuntimeError("fixture accepts only its synthetic URL")
                assert heartbeat() and not stop.is_set() and wall_seconds > 0
                assert on_attempt(url)
                return dict(
                    raw="青岚资料室周六上午九点开放。".encode(),
                    media_type="text/plain",
                    original_uri=url,
                    resolved_uri=url,
                    fetched_at=datetime.now(UTC).isoformat(),
                )

            source_worker.fetch_supervised = trial.fetch if trial else synthetic_fetch

        class RetainedServer(uvicorn.Server):
            def run(self, *args, **kwargs):
                try:
                    super().run(*args, **kwargs)
                except BaseException:
                    api_failed.set()
                finally:
                    if not api_stop_requested.is_set():
                        api_failed.set()

        server_type = RetainedServer if session else uvicorn.Server
        server = server_type(
            uvicorn.Config(
                app,
                log_level="critical",
                access_log=False,
                proxy_headers=False,
                timeout_graceful_shutdown=140,
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 15
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("fixture start failed")
            time.sleep(0.05)
        if trial:

            def work():
                try:
                    while not worker_stop.is_set():
                        source_worker.poll_sources(
                            SourceRepository(dsn),
                            "trial-source",
                            worker_stop,
                            logging.getLogger("trial"),
                        )
                        if worker_stop.is_set():
                            break
                        trial.index_one(workspace, worker_stop)
                        worker_stop.wait(0.25)
                except Exception:
                    control_state["worker_failed"] = True
                    worker_stop.set()
                    print('{"trial_worker":"stopped_after_error_no_automatic_retry"}', flush=True)

            worker_thread = threading.Thread(target=work, name="vka-trial-worker", daemon=True)
            worker_thread.start()
        control = root / "control.json"
        control_value = {
            "url": f"http://127.0.0.1:{port}/app/",
            "token": token,
            "dsn": dsn,
            "synthetic_only": True,
        }
        if session:
            retained.replace_private(root, "control.json", control_value)
        else:
            with control.open("x") as file:
                os.chmod(control, 0o600)
                json.dump(control_value, file)
        print(json.dumps({"control_file": str(control)}), flush=True)
        if trial:
            token_file = root / "api-token"
            if session is None:
                with token_file.open("x") as file:
                    os.chmod(token_file, 0o600)
                    file.write(token + "\n")
            print(
                json.dumps(
                    {
                        "mode": "synthetic_persistent" if session else "synthetic_temporary",
                        "url": f"http://127.0.0.1:{port}/app/",
                        "token_file": str(token_file),
                        "commands": ["status", "stop"],
                        "data_deleted_on_exit": session is None,
                        "workspace": str(root),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
        normal_stop = False
        for line in sys.stdin:
            if session and (api_failed.is_set() or not thread.is_alive()):
                retained.local.fail("trial_api_failed_workspace_preserved")
            command = line.strip()
            if command == "stop":
                normal_stop = True
                break
            if trial and command not in {"status", "stop"}:
                print('{"error":"trial_supports_status_or_stop_only"}', flush=True)
                continue
            if command == "restart":
                pg("-m", "fast", "-l", str(log), "-w", "restart")
                print('{"restart":"passed"}', flush=True)
            elif command == "collect" and args.supplements:
                code = source_worker.poll_sources(
                    SourceRepository(dsn),
                    "fixture-source",
                    threading.Event(),
                    logging.getLogger("fixture"),
                )
                claim = workspace.claim_import("fixture-index")
                if claim:
                    payload = workspace.payload(claim["id"], claim["lease_token"])
                    vectors = [
                        [1.0] + [0.0] * 1023 for doc in payload["documents"] for _ in doc["chunks"]
                    ]
                    workspace.publish(claim["id"], claim["lease_token"], vectors)
                print(
                    json.dumps(
                        {"synthetic_collection_exit": code, "index_published": claim is not None}
                    ),
                    flush=True,
                )
            elif command == "index" and args.removals:
                claim = workspace.claim_import("fixture-removal-index")
                if claim:
                    payload = workspace.payload(claim["id"], claim["lease_token"])
                    vectors = [
                        [1.0] + [0.0] * 1023 for doc in payload["documents"] for _ in doc["chunks"]
                    ]
                    workspace.publish(claim["id"], claim["lease_token"], vectors)
                print(json.dumps({"synthetic_index_published": claim is not None}), flush=True)
            elif command in ("normal", "slow", "timeout", "abstained", "empty"):
                control_state["mode"] = command
            elif command == "status":
                print(
                    json.dumps(
                        {
                            **control_state,
                            "ledger": BillingRepository(dsn).summary("fixture", "synthetic-chat"),
                        }
                    ),
                    flush=True,
                )
            else:
                print('{"error":"unknown_command"}', flush=True)
        if session and (not normal_stop or control_state.get("worker_failed")):
            retained.local.fail("trial_not_cleanly_stopped")
    finally:
        worker_stop.set()
        if worker_thread is not None:
            worker_thread.join(90)
            if worker_thread.is_alive():
                if session:
                    retained.local.fail("shutdown_incomplete_preserve_dependencies")
                raise RuntimeError("trial worker shutdown incomplete; preserving owned cluster")
        if server is not None:
            api_stop_requested.set()
            server.should_exit = True
        if thread is not None:
            thread.join(145)
            if thread.is_alive():
                if session:
                    retained.local.fail("shutdown_incomplete_preserve_dependencies")
                raise RuntimeError("fixture shutdown incomplete; preserving owned cluster")
        listener.close()
        if session and api_failed.is_set():
            retained.local.fail("trial_api_failed_workspace_preserved")
        if session and control_state.get("worker_failed"):
            retained.local.fail("trial_worker_failed_workspace_preserved")
        if session is None:
            if (data / "postmaster.pid").exists():
                pg("-m", "fast", "-w", "stop")
            shutil.rmtree(root)


if __name__ == "__main__":
    main()
