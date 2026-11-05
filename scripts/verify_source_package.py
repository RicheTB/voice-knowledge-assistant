"""Verify the DEV014 wheel offline, without PG, models or external HTTP.

Run with Python 3.11 and --report /absolute/new-report.json. Build the wheel
separately first. Only disposable environments are installed; no editable install,
lock update, source import or repository smoke helper is used. A failed run also
retains its command evidence in the exclusively created report. SIGKILL/host
failure cannot guarantee cleanup. RSS supervision requires observable /bin/ps.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

VERSION = "0.15.0"
WHEEL = f"voice_knowledge_assistant-{VERSION}-py3-none-any.whl"
ROOTS = {
    "vka_core": "packages/core/vka_core",
    "vka_api": "apps/api/vka_api",
    "vka_worker": "apps/worker/vka_worker",
}
REQUIRED = {
    "vka_core/sql/003_source_collection.sql",
    "vka_api/source_routes.py",
    *{
        f"vka_core/{name}.py"
        for name in (
            "source_extract",
            "source_parser",
            "source_supervisor",
            "source_fetch",
            "source_downloader",
            "fetch_supervisor",
            "source_jobs",
            "source_worker",
        )
    },
}
ENTRIES = (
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
)

# Applied before application imports. This is a regression tripwire, not a
# security sandbox. It denies Python socket IO, dotenv reads and model assets.
NO_IO = r"""
import os, signal, sys
def terminate_owned_probe(signum, frame):
    raise SystemExit(128 + signum)
signal.signal(signal.SIGTERM, terminate_owned_probe)
def no_io(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise AssertionError("unexpected network IO")
    if event == "open" and isinstance(args[0], (str, bytes)):
        path = os.fsdecode(args[0])
        if (os.path.basename(path) == ".env" or "/missing-model/" in path
                or path.endswith(("/missing-assets.json", ".onnx", ".safetensors"))):
            raise AssertionError("unexpected dotenv/model IO")
sys.addaudithook(no_io)
"""
ENTRY_RUN = '\nimport runpy; entry = sys.argv.pop(1); runpy.run_path(entry, run_name="__main__")'
LAUNCHER = NO_IO + ENTRY_RUN

INSTALL_PROBE = r"""
import hashlib, importlib, importlib.util, json
from importlib import metadata
from pathlib import Path
prefix = Path(sys.prefix).resolve()
assert sys.flags.isolated and sys.flags.ignore_environment and sys.flags.no_user_site
assert sys.prefix != sys.base_prefix
assert metadata.version("voice-knowledge-assistant") == "0.15.0"
assert metadata.version("pypdf") == "6.21.4"
absent = ["pytest", "ruff", "numpy", "onnxruntime", "tokenizers",
          "torch", "transformers", "sentence_transformers"]
assert all(importlib.util.find_spec(name) is None for name in absent)
distributions = {d.metadata["Name"]: d.version for d in metadata.distributions()}
for dist in metadata.distributions():
    direct = dist.read_text("direct_url.json")
    assert not direct or not json.loads(direct).get("dir_info", {}).get("editable")
dist = metadata.distribution("voice-knowledge-assistant")
direct = json.loads(dist.read_text("direct_url.json"))
assert "archive_info" in direct and direct["url"].endswith(".whl")
assert not list(prefix.rglob("*.egg-link"))
assert all("site-packages" not in str(p) or Path(p).resolve().is_relative_to(prefix)
           for p in sys.path)
hashes, origins = {}, {}
for name in ("vka_core", "vka_api", "vka_worker"):
    root = Path(importlib.import_module(name).__file__).resolve().parent
    assert root.is_relative_to(prefix)
    origins[name] = str(root)
    for path in sorted(root.rglob("*")):
        if path.suffix in (".py", ".sql"):
            assert not path.is_symlink()
            hashes[name + "/" + path.relative_to(root).as_posix()] = (
                hashlib.sha256(path.read_bytes()).hexdigest())
for name in ("source_extract", "source_parser", "source_supervisor", "source_fetch",
             "source_downloader", "fetch_supervisor", "source_jobs", "source_worker"):
    module = importlib.import_module("vka_core." + name)
    assert Path(module.__file__).resolve().is_relative_to(prefix)
print(json.dumps(dict(hashes=hashes, origins=origins, distributions=distributions,
    direct_url=direct, absent_dependencies=absent)))
"""

APP_PROBE = r"""
import asyncio, json
import psycopg
def forbidden(*args, **kwargs):
    raise AssertionError("unexpected database/model IO")
psycopg.connect = forbidden
psycopg.Connection.connect = forbidden
psycopg.AsyncConnection.connect = forbidden

from vka_api.main import create_app
from vka_core.config import Settings
from vka_core import local_encoding, embedding_eval
local_encoding.encode_vectors = forbidden
embedding_eval.BgeM3Encoder = forbidden

source_paths = {
    "/v1/topics/{topic_id}/collection-policy": {"get", "post"},
    "/v1/topics/{topic_id}/collections": {"post"},
    "/v1/topics/{topic_id}/source-uploads/{source_id}/{key}": {"post"},
    "/v1/topics/{topic_id}/collections/by-key/{key}": {"get"},
    "/v1/topics/{topic_id}/collections/{task_id}": {"get"},
    "/v1/topics/{topic_id}/collections/{task_id}/cancel": {"post"},
    "/v1/topics/{topic_id}/sources/{source_id}/provenance": {"get"},
}
all_paths = {
    "/v1/topics/{topic_id}/imports": {"get", "post"},
    "/v1/topics/{topic_id}/imports/{task_id}": {"get"},
    "/v1/topics/{topic_id}/imports/{task_id}/cancel": {"post"},
    "/v1/topics/{topic_id}/search": {"post"},
    "/v1/topics/{topic_id}/evidence/resolve": {"post"},
    "/v1/topics": {"get", "post"},
    "/v1/topics/{topic_id}/sources": {"get"},
    "/v1/topics/{topic_id}/jobs": {"get"},
    "/v1/chat/config": {"get"},
    "/v1/topics/{topic_id}/conversations": {"get", "post"},
    "/v1/topics/{topic_id}/conversations/{conversation_id}/history": {"get"},
    "/v1/topics/{topic_id}/conversations/{conversation_id}/delete": {"post"},
    "/v1/topics/{topic_id}/conversations/{conversation_id}/responses": {"post"},
    "/v1/topics/{topic_id}/conversations/{conversation_id}/responses/by-key": {"get"},
    "/v1/topics/{topic_id}/responses/{response_id}": {"get"},
    "/v1/topics/{topic_id}/responses/{response_id}/cancel": {"post"},
    "/v1/topics/{topic_id}/responses/{response_id}/snapshot": {"get"},
    "/v1/topics/{topic_id}/responses/{response_id}/events": {"get"},
    "/v1/memories": {"get", "post"},
    "/v1/memories/delete": {"post"},
    "/v1/topics/{topic_id}/model-policy": {"get", "post"},
    "/v1/topics/{topic_id}/model-policy/revoke": {"post"},
    "/v1/topics/{topic_id}/model-operations": {"get"},
    "/v1/model-operations/{operation_id}/reconcile": {"post"},
}
with_chat = sys.argv[1] == "chat"
base_paths = all_paths if with_chat else {path: all_paths[path] for path in (
    "/v1/topics/{topic_id}/imports", "/v1/topics/{topic_id}/imports/{task_id}",
    "/v1/topics/{topic_id}/imports/{task_id}/cancel", "/v1/topics/{topic_id}/search",
    "/v1/topics/{topic_id}/evidence/resolve", "/v1/topics",
    "/v1/topics/{topic_id}/sources", "/v1/topics/{topic_id}/jobs",
)}
def routes(app):
    return {path: set(methods) for path, methods in app.openapi()["paths"].items()
            if path.startswith("/v1/")}

defaults = Settings(_env_file=None)
assert not any(getattr(defaults, name) for name in (
    "api_imports_enabled", "api_search_enabled", "api_workspace_enabled",
    "api_chat_enabled", "api_sources_enabled", "search_cache_enabled"))
assert routes(create_app(defaults)) == {}
config = dict(
    _env_file=None, api_imports_enabled=True, api_search_enabled=True,
    api_workspace_enabled=True, api_chat_enabled=with_chat,
    web_dist="/missing-dist", search_model_root="/missing-model",
    search_assets="/missing-assets.json", search_retrieval_mode="hybrid",
    search_cache_enabled=True, search_cache_socket="/private/tmp/unused-redis/sock",
    api_token="synthetic-package-token_1234567890",
    database_url="host=/private/tmp/unused user=test dbname=test",
)
disabled = create_app(Settings(**config))
assert routes(disabled) == base_paths
assert not hasattr(disabled.state, "source_repository")
enabled = create_app(Settings(**config, api_sources_enabled=True))
assert routes(enabled) == {**base_paths, **source_paths}, routes(enabled)
assert hasattr(enabled.state, "source_repository")
if with_chat:
    assert enabled.state.chat_service.runtime is None
assert enabled.openapi()["info"]["version"] == "0.15.0"
for path, methods in enabled.openapi()["paths"].items():
    if path.startswith("/v1/"):
        assert all(op["security"] == [{"LocalBearer": []}] for op in methods.values())
async def lifespan(app):
    async with app.router.lifespan_context(app):
        assert app.state.started
    assert not app.state.started
asyncio.run(lifespan(disabled))
asyncio.run(lifespan(enabled))
print(json.dumps(dict(
    source_routes={p: sorted(m) for p, m in source_paths.items()},
    enabled_routes={p: sorted(m) for p, m in routes(enabled).items()},
    defaults_off=True, factory_and_lifespan_without_io=True)))
"""

PARSER_PROBE = r"""
import io, json, signal, stat, subprocess, tempfile, threading
from pathlib import Path
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from vka_core import source_supervisor as supervisor

assert sys.flags.isolated
children, directories, rss_samples = [], [], []
original_start, original_sample = supervisor._start_parser, supervisor._sample_rss
def observe_start(inp, out, media, cwd):
    directories.append(Path(cwd))
    assert stat.S_IMODE(Path(cwd).stat().st_mode) == 0o700
    assert all(stat.S_IMODE(os.fstat(f.fileno()).st_mode) == 0o600 for f in (inp, out))
    child = original_start(inp, out, media, cwd)
    children.append(child)
    assert child.args[0] == sys.executable
    assert "-I" in child.args[1:child.args.index("-m")]
    assert set(child.args[1:child.args.index("-m")]) <= {"-I", "-B"}
    assert child.args[child.args.index("-m"):] == [
        "-m", "vka_core.source_parser", "--media-type", media]
    return child
def observe_rss(child, timeout):
    value = original_sample(child, timeout)  # Real /bin/ps, never mocked.
    rss_samples.append(value)
    return value
supervisor._start_parser, supervisor._sample_rss = observe_start, observe_rss
spawned = []
def audit_spawn(event, args):
    if event == "subprocess.Popen":
        spawned.append(args[1])
        if "vka_core.source_parser" in args[1] and args[3] is not None:
            assert "PYTHONPATH" not in args[3] and "VKA_PACKAGE_SENTINEL" not in args[3]
sys.addaudithook(audit_spawn)

writer = PdfWriter()
writer.add_metadata({"/Title": "Synthetic DEV014 PDF"})
for text in (b"Synthetic PDF page one", b"Synthetic PDF page two"):
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):
        DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 250 Td (" + text + b") Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
memory = io.BytesIO()
writer.write(memory)
fixtures = [
    ("e\u0301\r\n合成资料".encode(), "text/plain", dict(
        text="é\n合成资料", title="", page_count=None, media_type="text/plain",
        parser_version="vka-source-v1/pypdf-6.21.4")),
    (memory.getvalue(), "application/pdf", dict(
        text="--- Page 1 ---\nSynthetic PDF page one\n\n--- Page 2 ---\nSynthetic PDF page two",
        title="Synthetic DEV014 PDF", page_count=2, media_type="application/pdf",
        parser_version="vka-source-v1/pypdf-6.21.4")),
]
results = []
def direct(raw, media, expected, code=0, stderr=b""):
    child = subprocess.Popen([sys.executable, "-I", "-m", "vka_core.source_parser",
        "--media-type", media], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, start_new_session=True)
    children.append(child)
    try:
        out, err = child.communicate(raw, timeout=15)
        assert child.returncode == code and err == stderr, (child.returncode, err)
        assert json.loads(out) == expected, out
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=3)

try:
    for raw, media, expected in fixtures:
        direct(raw, media, expected)
        actual = supervisor.parse_source(raw, media, lambda: True, threading.Event(),
                                         wall_seconds=15)
        assert actual == expected, actual
        results.append(actual)
    direct(b"\xff", "text/plain", {"error": {"code": "invalid_source"}},
           code=2, stderr=b"invalid_source\n")
    try:
        supervisor.parse_source(b"\xff", "text/plain", lambda: True, threading.Event())
    except supervisor.SourceProcessError as exc:
        assert exc.code == "invalid_source"
    else:
        raise AssertionError("invalid UTF8 accepted")
    # An owned sleeping fixture exercises the watchdog's failure cleanup. It is
    # deliberately distinct from the actual parser executions above.
    def sleeping_child(inp, out, media, cwd):
        directories.append(Path(cwd))
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(20)"],
            stdin=inp, stdout=out, stderr=subprocess.DEVNULL, cwd=cwd,
            env={"PATH": "/usr/bin:/bin"}, start_new_session=True, close_fds=True)
        children.append(child)
        return child
    supervisor._start_parser = sleeping_child
    try:
        supervisor.parse_source(b"owned fixture", "text/plain", lambda: True,
                                 threading.Event(), wall_seconds=0.3)
    except supervisor.SourceProcessError as exc:
        assert exc.code == "resource_limit", exc.code
    else:
        raise AssertionError("wall bound ignored")
    assert rss_samples and any(value > 0 for value in rss_samples)
    assert any(command[0] == "/bin/ps" for command in spawned)
    assert all(child.poll() is not None for child in children)
    assert all(not path.exists() for path in directories)
    assert not any(t.name == "vka-source-watchdog" for t in threading.enumerate())
    assert not list(Path(tempfile.gettempdir()).glob("vka-source-*"))
    print(json.dumps(dict(results=results, invalid_utf8_rejected=True,
        owned_fixture_wall_limit=True, child_returncodes=[c.returncode for c in children],
        private_directories_removed=len(directories), real_ps_rss_samples=rss_samples,
        parser_commands_isolated=True, watchdog_joined=True)))
finally:
    # Rescue does not make a production cleanup failure pass the assertions.
    for child in children:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=3)
"""


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(repo: Path) -> dict[str, str]:
    return {
        name + "/" + path.relative_to(repo / relative).as_posix(): digest(path)
        for name, relative in ROOTS.items()
        for path in sorted((repo / relative).rglob("*"))
        if path.suffix in (".py", ".sql")
    }


def match(actual: dict, expected: dict, label: str) -> None:
    if actual != expected:
        raise RuntimeError(
            label
            + " mismatch: "
            + json.dumps(
                {
                    "missing": sorted(expected.keys() - actual.keys()),
                    "extra": sorted(actual.keys() - expected.keys()),
                    "changed": sorted(
                        k for k in actual.keys() & expected.keys() if actual[k] != expected[k]
                    ),
                }
            )
        )


def stop(process: subprocess.Popen) -> None:
    # All launches below own a new process group. Kill that group even if its
    # leader exited, so a timeout never leaves an inherited-pipe child behind.
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=5)


class Commands:
    def __init__(self, report: dict, env: dict[str, str], cwd: Path):
        self.report, self.env, self.cwd = report, env, cwd

    def run(self, label: str, argv: list[str], *, cwd=None, timeout=30) -> str:
        record = {"label": label, "argv": argv, "cwd": str(cwd or self.cwd)}
        self.report["commands"].append(record)
        process = None
        try:
            process = subprocess.Popen(
                argv,
                cwd=cwd or self.cwd,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                close_fds=True,
            )
            out, err = process.communicate(timeout=timeout)
            record.update(
                returncode=process.returncode,
                stdout=out.decode(errors="replace"),
                stderr=err.decode(errors="replace"),
            )
            if process.returncode:
                raise RuntimeError(label + " failed; see command stderr in report")
            print(label + " passed", flush=True)
            return record["stdout"]
        except subprocess.TimeoutExpired:
            record["timed_out"] = True
            stop(process)
            out, err = process.communicate(timeout=5)
            record.update(
                returncode=process.returncode,
                stdout=out.decode(errors="replace"),
                stderr=err.decode(errors="replace"),
            )
            raise RuntimeError(label + " timed out") from None
        finally:
            if process is not None:
                stop(process)
                record.setdefault("returncode", process.returncode)


def loopback(commands: Commands, py: Path, entry: Path) -> dict:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    env = dict(
        commands.env,
        VKA_APP_ENV="test",
        VKA_API_HOST="127.0.0.1",
        VKA_API_PORT=str(port),
        VKA_LOG_LEVEL="INFO",
    )
    # Uvicorn owns SIGTERM and restores/re-raises it after lifespan cleanup.
    # Do not replace the real API exit semantics with the probe's unwind hook.
    api_launcher = NO_IO + "\nsignal.signal(signal.SIGTERM, signal.SIG_DFL)" + ENTRY_RUN
    argv = [str(py), "-I", "-c", api_launcher, str(entry)]
    record = {"label": "api-loopback-shutdown", "argv": argv, "port": port}
    commands.report["commands"].append(record)
    process = None
    with tempfile.TemporaryFile() as logs:
        try:
            process = subprocess.Popen(
                argv,
                cwd=commands.cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=logs,
                stderr=logs,
                start_new_session=True,
                close_fds=True,
            )
            client = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 15
            while True:
                if process.poll() is not None:
                    raise RuntimeError("API exited before readiness")
                try:
                    with client.open(f"http://127.0.0.1:{port}/health/ready", timeout=1) as r:
                        ready = json.load(r)
                    break
                except (URLError, TimeoutError):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("API readiness timed out") from None
                    time.sleep(0.05)
            assert ready == {
                "status": "ready",
                "scope": "offline_foundation",
                "product_ready": False,
                "dependencies": {
                    name: "not_configured" for name in ("database", "redis", "queue", "models")
                },
            }
            with client.open(f"http://127.0.0.1:{port}/health/live", timeout=1) as r:
                assert json.load(r) == {"status": "alive", "service": "api"}
            with client.open(f"http://127.0.0.1:{port}/openapi.json", timeout=1) as r:
                assert not any(p.startswith("/v1/") for p in json.load(r)["paths"])
            process.terminate()
            code = process.wait(timeout=5)
            logs.seek(0)
            output = logs.read().decode(errors="replace")
            assert code in (0, -signal.SIGTERM), code
            assert "Application shutdown complete" in output
            assert "Finished server process" in output
            return {"ready": ready, "graceful_shutdown": True, "returncode": code}
        finally:
            if process is not None:
                stop(process)
                record["returncode"] = process.returncode
            logs.seek(0)
            record["logs"] = logs.read().decode(errors="replace")


def verify(repo: Path, uv: Path, report: dict) -> None:
    expected = manifest(repo)
    if not REQUIRED <= expected.keys():
        raise RuntimeError("required DEV014 resources missing from source")
    report["source_resource_hashes"] = expected
    inputs = {name: digest(repo / name) for name in ("pyproject.toml", "uv.lock")}
    report["input_hashes"] = inputs
    wheel = repo / "dist" / WHEEL
    report["wheel_path"] = str(wheel)
    report["wheel_sha256"] = digest(wheel)
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise RuntimeError("duplicate wheel members")
        wheel_hashes = {
            name: hashlib.sha256(archive.read(name)).hexdigest()
            for name in names
            if Path(name).suffix in (".py", ".sql")
        }
    match(wheel_hashes, expected, "wheel/source resources")
    report["wheel_resource_hashes"] = wheel_hashes
    env = {
        "PATH": str(uv.parent) + ":/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "UV_OFFLINE": "1",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_CACHE_DIR": str(Path.home() / ".cache/uv"),
    }
    with tempfile.TemporaryDirectory(prefix="vka-dev014-package-", dir="/private/tmp") as tmp:
        root = Path(tmp)
        report["temporary_root"] = str(root)
        # Poison both cwd and parent PYTHONPATH. Startup hooks and shadow modules
        # would leave a marker/raise if an application launch omitted isolation.
        marker = root / "pollution-ran"
        poison = root / "poison"
        poison.mkdir()
        hook = f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
        for folder in (root, poison):
            (folder / "sitecustomize.py").write_text(hook)
            (folder / "usercustomize.py").write_text(hook)
            for module in (*ROOTS, "pypdf"):
                (folder / (module + ".py")).write_text("raise RuntimeError('shadow imported')\n")
        temp = root / "tmp"
        temp.mkdir()
        env.update(
            TMPDIR=str(temp),
            PYTHONPATH=str(poison),
            VKA_PACKAGE_SENTINEL="synthetic-do-not-inherit",
        )
        commands = Commands(report, env, root)
        requirements = root / "requirements.txt"
        commands.run(
            "export-runtime-offline",
            [
                str(uv),
                "export",
                "--offline",
                "--frozen",
                "--no-dev",
                "--no-default-groups",
                "--no-emit-project",
                "--no-hashes",
                "--output-file",
                str(requirements),
            ],
            cwd=repo,
        )
        report["runtime_requirements"] = requirements.read_text()
        commands.run(
            "create-venv-offline",
            [
                str(uv),
                "venv",
                "--offline",
                "--no-project",
                "--python",
                str(repo / ".venv/bin/python"),
                str(root / "venv"),
            ],
        )
        py = root / "venv/bin/python"
        snapshot = root / WHEEL
        shutil.copyfile(wheel, snapshot)
        assert digest(snapshot) == report["wheel_sha256"]
        commands.run(
            "install-wheel-offline",
            [
                str(uv),
                "pip",
                "install",
                "--offline",
                "--no-config",
                "--python",
                str(py),
                "-r",
                str(requirements),
                str(snapshot),
            ],
            timeout=120,
        )
        commands.run(
            "installed-dependency-check",
            [str(uv), "pip", "check", "--offline", "--no-config", "--python", str(py)],
        )
        installed = json.loads(
            commands.run("installed-resources", [str(py), "-I", "-c", NO_IO + INSTALL_PROBE])
        )
        match(installed.pop("hashes"), expected, "installed/source resources")
        report["installed_resource_hashes"] = expected
        report["installed_environment"] = installed
        assert installed["direct_url"]["url"] == snapshot.as_uri()
        report["app_factory"] = json.loads(
            commands.run(
                "source-app-routes-and-lifespan", [str(py), "-I", "-c", NO_IO + APP_PROBE, "source"]
            )
        )
        app_failure = None
        try:
            report["chat_factory"] = json.loads(
                commands.run(
                    "enabled-app-routes-and-lifespan",
                    [str(py), "-I", "-c", NO_IO + APP_PROBE, "chat"],
                )
            )
        except RuntimeError as exc:
            # Still collect independent parser/CLI/loopback evidence, but the
            # report remains failed and the process exits nonzero below.
            app_failure = exc
        report["parser"] = json.loads(
            commands.run(
                "actual-parser-and-supervision",
                [str(py), "-I", "-c", NO_IO + PARSER_PROBE],
                timeout=60,
            )
        )
        launcher = LAUNCHER
        for entry in ENTRIES:
            output = commands.run(
                entry + "-help",
                [str(py), "-I", "-c", launcher, str(root / "venv/bin" / entry), "--help"],
            )
            assert "usage:" in output.lower() and "--help" in output
        report["entrypoint_help"] = list(ENTRIES)
        commands.run(
            "offline-worker-once",
            [str(py), "-I", "-c", launcher, str(root / "venv/bin/vka-worker"), "--once"],
        )
        assert "queue=not_configured" in report["commands"][-1]["stderr"]
        report["offline_worker_once"] = True
        report["api_loopback_shutdown"] = loopback(commands, py, root / "venv/bin/vka-api")
        assert not marker.exists(), "parent PYTHONPATH/cwd startup pollution executed"
        assert not list(temp.iterdir()), "subprocess temporary directories leaked"
        report["parent_pythonpath_and_cwd_pollution_ignored"] = True
        match(manifest(repo), expected, "source changed during verification")
        match(
            {name: digest(repo / name) for name in inputs},
            inputs,
            "project/lock changed during verification",
        )
        assert digest(wheel) == report["wheel_sha256"], "wheel changed during verification"
        if app_failure is not None:
            raise app_failure
    assert not root.exists(), "verification environment cleanup failed"
    report["temporary_root_removed"] = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--uv", type=Path, default=Path("/Users/zyb/.local/bin/uv"))
    args = parser.parse_args(argv)
    if sys.flags.optimize:
        parser.error("verification requires assertions; do not use -O")

    def interrupted(signum, frame):
        raise KeyboardInterrupt("verification interrupted")

    signal.signal(signal.SIGTERM, interrupted)
    if (
        not args.report.is_absolute()
        or args.report.exists()
        or args.report.is_symlink()
        or not args.report.parent.is_dir()
    ):
        parser.error("report must be a new absolute path with an existing parent")
    # Reserve before any work; x also closes the check/create race for symlinks.
    with args.report.open("x", encoding="utf-8") as output:
        report = {
            "status": "failed",
            "package": VERSION,
            "commands": [],
            "verifier_sha256": digest(Path(__file__)),
            "limits": [
                "synthetic fixtures only; no PG, external fetch or model validation",
                "RSS is sampled; neither pypdf nor audit hooks are a sandbox",
                "SIGKILL/host failure may prevent cleanup and report completion",
            ],
        }
        try:
            verify(Path(__file__).resolve().parents[1], args.uv, report)
            report["status"] = "passed"
        except (Exception, KeyboardInterrupt) as exc:
            report["error"] = {"type": type(exc).__name__, "message": str(exc)}
            print("FAIL: " + str(exc), file=sys.stderr)
        finally:
            temporary = report.get("temporary_root")
            if temporary:
                report["temporary_root_removed"] = not Path(temporary).exists()
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")
    print(f"{report['status'].upper()}: {args.report}")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
