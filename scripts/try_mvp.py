"""Start a synthetic trial: temporary by default, or retained in an explicit workspace."""

import argparse
import importlib.metadata
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
PG_BIN = Path("/opt/homebrew/opt/postgresql@17/bin")
MODE = "synthetic_ephemeral"
# Match web_routes._ASSET; the trial copies the same build, it does not add routes.
ASSET = re.compile(r"assets/[A-Za-z0-9_-]+\.(js|css)")


class Resources(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []
        self.has_base_href = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "base" and "href" in values:
            self.has_base_href = True
        if tag == "script" and "src" in values:
            self.paths.append(values["src"])
        if tag == "link" and "href" in values:
            self.paths.append(values["href"])


def web_ready(web_dist):
    """Check referenced build files; never execute HTML or fetch URLs."""
    try:
        if not web_dist.is_absolute() or web_dist.is_symlink():
            return False
        root = web_dist.resolve(strict=True)
        files = directories = total_bytes = 0
        for entry in root.rglob("*"):
            info = entry.lstat()
            if stat.S_ISREG(info.st_mode):
                files += 1
                total_bytes += info.st_size
            elif stat.S_ISDIR(info.st_mode):
                directories += 1
            else:
                return False
            if files > 512 or directories > 512 or total_bytes > 64 * 1024**2:
                return False
        if (root / "assets/vka-trial-mode.css").exists():
            return False
        index = root / "index.html"
        if not index.resolve(strict=True).is_relative_to(root) or index.stat().st_size > 1_048_576:
            return False
        parser = Resources()
        original = index.read_text(encoding="utf-8")
        if original.count("<body>") != 1 or original.count("</head>") != 1:
            return False
        parser.feed(original)
        if parser.has_base_href or not parser.paths:
            return False
        for value in parser.paths:
            url = urlsplit(value)
            if url.scheme or url.netloc or not url.path:
                return False
            path = unquote(url.path)
            if path.startswith("/"):
                # FastAPI mounts this build at /app, not at the filesystem root.
                if not path.startswith("/app/"):
                    return False
                path = path[len("/app/") :]
            if not ASSET.fullmatch(path):
                return False
            target = (root / path).resolve(strict=True)
            if not target.is_relative_to(root) or not target.is_file():
                return False
        return True
    except (OSError, UnicodeError, ValueError, RuntimeError):
        return False


def dependencies_ready(repo_root):
    try:
        if tomllib is None:
            return False
        paths = [repo_root / "pyproject.toml", repo_root / "uv.lock"]
        if any(path.stat().st_size > 1_048_576 for path in paths):
            return False
        project, lock = [tomllib.loads(path.read_text(encoding="utf-8")) for path in paths]
        versions = {
            row["name"].lower().replace("_", "-"): row["version"] for row in lock["package"]
        }
        requirements = project["project"]["dependencies"]
        if not requirements:
            return False
        for requirement in requirements:
            match = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
            if match is None:
                return False
            name = match[0].lower().replace("_", "-")
            if importlib.metadata.version(name) != versions[name]:
                return False
        return True
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        importlib.metadata.PackageNotFoundError,
    ):
        return False


def local_packages_ready(repo_root):
    try:
        packages = {"vka_api": "apps/api", "vka_core": "packages/core"}
        for name, directory in packages.items():
            spec = importlib.util.find_spec(name)
            expected = repo_root / directory / name / "__init__.py"
            if not spec or not spec.origin or Path(spec.origin).resolve() != expected.resolve():
                return False
        return True
    except (OSError, ImportError, ValueError, RuntimeError):
        return False


def postgres_ready():
    """Read version and extension installation only; never initialize a cluster."""
    try:
        if not all(
            os.access(PG_BIN / name, os.X_OK)
            for name in ("postgres", "pg_ctl", "initdb", "pg_config")
        ):
            return False
        options = {"text": True, "stderr": subprocess.DEVNULL, "timeout": 5}
        version = subprocess.check_output([PG_BIN / "postgres", "--version"], **options)
        if not re.fullmatch(r"postgres \(PostgreSQL\) 17\.\d+(?:[^\n]*)\n?", version):
            return False
        share = Path(
            subprocess.check_output([PG_BIN / "pg_config", "--sharedir"], **options).strip()
        )
        return share.is_absolute() and (share / "extension/vector.control").is_file()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def preflight(repo_root: Path, web_dist: Path) -> dict:
    checks = []

    def check(identifier, ok, detail):
        checks.append({"id": identifier, "ok": bool(ok), "detail": detail})

    check("python", sys.version_info[:2] == (3, 11), "需要 Python 3.11。")
    check(
        "venv",
        Path(sys.prefix).resolve() == (repo_root / ".venv").resolve(),
        "请使用本仓库 .venv/bin/python。",
    )
    check(
        "dependencies",
        dependencies_ready(repo_root),
        "应用直接依赖须与 uv.lock 版本一致；本入口不会安装依赖。",
    )
    check(
        "packages",
        local_packages_ready(repo_root),
        "API/core 须以本仓库的可编辑包安装；请按本机手册准备环境。",
    )
    check(
        "fixture",
        all(
            (repo_root / "scripts" / name).is_file()
            for name in ("chat_fixture.py", "trial_support.py")
        ),
        "需要仓库现有模拟试用脚本。",
    )
    check(
        "web",
        web_ready(web_dist),
        "需要完整前端构建；在 apps/client 使用已安装的 Node24 运行 npm run build。",
    )
    check(
        "postgres",
        postgres_ready(),
        "需要现有 Homebrew PostgreSQL17 工具与 pgvector 扩展；本入口不会安装或启动它来检查。",
    )
    return {"ready": all(row["ok"] for row in checks), "mode": MODE, "checks": checks}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="只检查，不创建数据或启动服务")
    parser.add_argument("--json", action="store_true", help="配合 --check 输出 JSON")
    parser.add_argument("--web-dist", type=Path, default=ROOT / "apps/client/dist")
    parser.add_argument("--workspace", type=Path, help="保留模拟工作区的绝对路径；仅用于合成资料")
    parser.add_argument(
        "--create-workspace", action="store_true", help="首次创建全新的保留模拟工作区"
    )
    args = parser.parse_args(argv)
    if args.json and not args.check:
        parser.error("--json requires --check")
    if not args.web_dist.is_absolute():
        parser.error("--web-dist must be an absolute directory")
    if args.create_workspace and args.workspace is None:
        parser.error("--create-workspace requires --workspace")
    if args.workspace is not None and not args.workspace.is_absolute():
        parser.error("--workspace must be an absolute path")
    result = preflight(ROOT, args.web_dist)
    if args.workspace is not None:
        result["mode"] = "synthetic_persistent"
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("模拟试用环境：" + ("检查通过" if result["ready"] else "尚未准备好"), flush=True)
        for row in result["checks"]:
            if not row["ok"]:
                print(f"- {row['id']}: {row['detail']}", flush=True)
    if not result["ready"]:
        return 2
    if args.check:
        return 0
    if args.workspace is None:
        print(
            "即将启动临时模拟工作区。无真实费用；仅用合成资料。输入 stop 正常退出后数据删除。",
            flush=True,
        )
    else:
        print(
            "即将启动本机保留模拟工作区。无真实费用；仅用合成资料。"
            "输入 stop 正常退出后数据保留；删除主题不等于删除整个工作区。",
            flush=True,
        )
    print(
        "启动后打开输出的 url，从 token_file 文件读取登录令牌；不要将令牌发到聊天中。", flush=True
    )
    try:
        command = [
            sys.executable,
            "-I",
            str(ROOT / "scripts/chat_fixture.py"),
            "--trial",
            "--web-dist",
            str(args.web_dist),
        ]
        if args.workspace is not None:
            command.extend(["--workspace", str(args.workspace)])
            if args.create_workspace:
                command.append("--create-workspace")
        os.execv(sys.executable, command)
    except OSError:
        print("模拟试用进程未能启动；请核对本仓库 Python 与脚本权限。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
