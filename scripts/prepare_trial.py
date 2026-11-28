"""Prepare repo-local dependencies/build for the synthetic local trial only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "apps/client"
PG_BIN = Path("/opt/homebrew/opt/postgresql@17/bin")
EXCLUDED_CLIENT_DIRS = {"node_modules", "dist", "coverage", ".vite"}
SAFE_ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
VITE_WRITE_DIRS = {".vite", ".vite-temp"}
INSTALL_PROFILE = "locked-dev-optional-v2"


class PrepareError(RuntimeError):
    """An actionable preparation failure."""


def run_capture(argv: list[str], *, cwd: Path, timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, cwd=cwd, env=child_environment(), text=True, capture_output=True, timeout=timeout
    )


def child_environment() -> dict[str, str]:
    """Keep model/provider secrets and tool redirection variables out of child processes."""
    allowed = {"HOME", "PATH", "TMPDIR", "TMP", "TEMP", "LANG", "USER", "LOGNAME", "SHELL"}
    result = {
        key: value
        for key, value in os.environ.items()
        if key in allowed or key.startswith("LC_")
    }
    for key in ("SYSTEMROOT", "WINDIR"):
        if key in os.environ:
            result[key] = os.environ[key]
    return result


def run_step(label: str, argv: list[str], *, cwd: Path) -> None:
    print(f"\n== {label} ==", flush=True)
    try:
        result = subprocess.run(argv, cwd=cwd, env=child_environment(), check=False)
    except OSError as exc:
        raise PrepareError(f"无法执行步骤“{label}”：{exc}") from exc
    if result.returncode:
        raise PrepareError(
            f"步骤“{label}”失败（exit {result.returncode}）；修复该错误后可安全重试。"
        )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def tree_digest(root: Path, *, exclude_top_level: set[str] | None = None) -> str | None:
    """Hash a local tree deterministically; reject links and special files."""
    if not root.exists():
        return None
    if root.is_symlink() or not root.is_dir():
        raise PrepareError(f"拒绝读取非普通目录：{root}")
    excluded = exclude_top_level or set()
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if relative.parts[0] in excluded:
            continue
        if is_sensitive_build_name(relative.name):
            continue
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise PrepareError(f"目录中含符号链接，拒绝继续：{path}")
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode):
            raise PrepareError(f"目录中含非普通文件，拒绝继续：{path}")
        digest.update(relative.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(stat.S_IMODE(info.st_mode).to_bytes(2, "big"))
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        digest.update(b"\0")
    return digest.hexdigest()


def reject_symlink_paths(paths: tuple[Path, ...]) -> None:
    for path in paths:
        if path.is_symlink():
            raise PrepareError(f"拒绝改写仓库外的符号链接目标：{path}")


def ensure_no_vite_environment_files() -> None:
    for current, directories, files in os.walk(CLIENT, topdown=True, followlinks=False):
        current_path = Path(current)
        relative = current_path.relative_to(CLIENT)
        if relative == Path("."):
            directories[:] = [name for name in directories if name not in EXCLUDED_CLIENT_DIRS]
        for name in files:
            normalized_name = name.casefold()
            is_env_file = normalized_name == ".env" or normalized_name.startswith(".env.")
            in_public = bool(relative.parts) and relative.parts[0].casefold() == "public"
            if is_env_file and (normalized_name not in SAFE_ENV_TEMPLATES or in_public):
                raise PrepareError(
                    f"发现客户端本地环境文件 {relative / name}；"
                    "为避免构建/静态资源处理读取潜在密钥，"
                    "请先由你自行安全移出该文件后重试。准备器不会读取其内容。"
                )
            if in_public and normalized_name == ".npmrc":
                raise PrepareError(
                    f"发现可能被复制进试用构建的客户端配置文件 {relative / name}；"
                    "请先由你自行安全移出该文件后重试。"
                )


def is_sensitive_build_name(name: str) -> bool:
    normalized = name.casefold()
    return normalized == ".npmrc" or normalized == ".env" or normalized.startswith(".env.")


def find_sensitive_build_file(root: Path) -> Path | None:
    """Find environment or npm configuration filenames without reading them."""
    if not root.is_dir():
        return None
    for current, _, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        for name in files:
            if is_sensitive_build_name(name):
                return current_path / name
    return None


def _constraint_matches(values: list[str] | None, actual: str) -> bool:
    if not values:
        return True
    normalized = {value.lower() for value in values}
    actual = actual.lower()
    if f"!{actual}" in normalized:
        return False
    positive = {value for value in normalized if not value.startswith("!")}
    return not positive or actual in positive


def missing_platform_optional_packages(
    lock: dict, node_modules: Path, *, platform_name: str, architecture: str, libc: str | None
) -> list[str]:
    """Return locked platform-specific optional packages missing from node_modules."""
    missing = []
    packages = lock.get("packages", {})
    if not isinstance(packages, dict):
        raise PrepareError("package-lock.json缺少有效的packages映射。")
    for relative, metadata in packages.items():
        if not isinstance(relative, str) or not relative.startswith("node_modules/"):
            continue
        if not isinstance(metadata, dict) or metadata.get("optional") is not True:
            continue
        constraints = (metadata.get("os"), metadata.get("cpu"), metadata.get("libc"))
        if not any(constraints):
            continue
        if not _constraint_matches(metadata.get("os"), platform_name):
            continue
        if not _constraint_matches(metadata.get("cpu"), architecture):
            continue
        if metadata.get("libc") and libc and not _constraint_matches(metadata["libc"], libc):
            continue
        if metadata.get("libc") and not libc:
            continue
        installed = node_modules.parent / relative
        package_json = installed / "package.json"
        if not installed.is_dir() or installed.is_symlink() or not package_json.is_file():
            missing.append(relative.removeprefix("node_modules/"))
    return missing


def platform_optional_packages_digest(
    lock: dict, node_modules: Path, *, platform_name: str, architecture: str, libc: str | None
) -> str | None:
    """Hash complete installed trees for locked optional packages selected on this runtime."""
    missing = missing_platform_optional_packages(
        lock,
        node_modules,
        platform_name=platform_name,
        architecture=architecture,
        libc=libc,
    )
    if missing:
        return None
    digest = hashlib.sha256()
    packages = lock.get("packages", {})
    for relative, metadata in sorted(packages.items()):
        if not isinstance(relative, str) or not relative.startswith("node_modules/"):
            continue
        if not isinstance(metadata, dict) or metadata.get("optional") is not True:
            continue
        constraints = (metadata.get("os"), metadata.get("cpu"), metadata.get("libc"))
        if not any(constraints):
            continue
        if not _constraint_matches(metadata.get("os"), platform_name):
            continue
        if not _constraint_matches(metadata.get("cpu"), architecture):
            continue
        if metadata.get("libc") and libc and not _constraint_matches(metadata["libc"], libc):
            continue
        if metadata.get("libc") and not libc:
            continue
        package_tree = tree_digest(node_modules.parent / relative)
        if package_tree is None:
            return None
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(package_tree.encode("ascii"))
        digest.update(b"\0")
    return digest.hexdigest()


def ensure_safe_vite_write_dirs(node_modules: Path) -> None:
    for name in VITE_WRITE_DIRS:
        root = node_modules / name
        if root.is_symlink():
            raise PrepareError(f"拒绝使用符号链接Vite写入目录：{root}")
        if not root.exists():
            continue
        if not root.is_dir():
            raise PrepareError(f"Vite写入路径不是普通目录：{root}")
        for path in root.rglob("*"):
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not (
                stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
            ):
                raise PrepareError(f"Vite写入目录含链接或特殊文件：{path}")


def make_install_state(
    lock_digest: str,
    node_version: str,
    npm_version: str,
    platform_optional_digest: str | None = None,
) -> dict[str, str | None]:
    return {
        "install_profile": INSTALL_PROFILE,
        "package_lock_sha256": lock_digest,
        "node_version": node_version,
        "npm_version": npm_version,
        "platform_optional_sha256": platform_optional_digest,
    }


def read_state(path: Path) -> dict | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise PrepareError(f"无法检查状态文件：{path} ({exc})") from exc
    if stat.S_ISLNK(info.st_mode):
        raise PrepareError(f"拒绝读取符号链接状态文件：{path}")
    if not stat.S_ISREG(info.st_mode):
        raise PrepareError(f"拒绝读取非普通状态文件：{path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def write_state(path: Path, value: dict) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise PrepareError(f"拒绝写入符号链接状态路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".vka-state-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def version_output(argv: list[str], *, cwd: Path) -> str:
    try:
        result = run_capture(argv, cwd=cwd)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PrepareError(f"无法读取工具版本：{' '.join(argv)} ({exc})") from exc
    if result.returncode:
        raise PrepareError(f"工具版本检查失败：{' '.join(argv)}")
    return (result.stdout or result.stderr).strip()


def check_postgres17() -> None:
    required = ("postgres", "pg_ctl", "initdb", "pg_config")
    missing = [
        name
        for name in required
        if not (PG_BIN / name).is_file() or not os.access(PG_BIN / name, os.X_OK)
    ]
    if missing:
        raise PrepareError(
            "缺少Homebrew PostgreSQL 17工具："
            + ", ".join(missing)
            + f"（预期目录 {PG_BIN}）。按本机手册安装前置；本命令不会安装或启动数据库。"
        )
    version = version_output([str(PG_BIN / "postgres"), "--version"], cwd=ROOT)
    if not re.fullmatch(r"postgres \(PostgreSQL\) 17\.\d+(?:[^\n]*)", version):
        raise PrepareError(f"PostgreSQL版本不匹配：{version}；需要17.x，本命令不会修改现有服务。")
    sharedir = version_output([str(PG_BIN / "pg_config"), "--sharedir"], cwd=ROOT)
    extension = Path(sharedir) / "extension/vector.control"
    if not Path(sharedir).is_absolute() or not extension.is_file():
        raise PrepareError(
            "PostgreSQL 17目录中未找到pgvector扩展；本命令不会安装或修改数据库扩展。"
        )


def required_tools() -> tuple[str, str]:
    if sys.version_info[:2] != (3, 11):
        raise PrepareError("准备器需要Python 3.11；请从根目录的准备模拟试用.command运行。")
    for name in ("uv", "npm", "node"):
        if shutil.which(name) is None:
            raise PrepareError(
                f"缺少命令 {name}；请按docs/FIRST-TRIAL.md准备系统前置，不会自动安装系统软件。"
            )
    uv_version = version_output(["uv", "--version"], cwd=ROOT)
    npm_version = version_output(["npm", "--version"], cwd=CLIENT)
    node_version = version_output(["node", "--version"], cwd=CLIENT)
    if not re.fullmatch(r"uv \d+\.\d+\.\d+.*", uv_version):
        raise PrepareError(f"无法识别uv版本：{uv_version}")
    if not re.fullmatch(r"\d+\.\d+\.\d+", npm_version):
        raise PrepareError(f"无法识别npm版本：{npm_version}")
    return npm_version, node_version


def expected_node_version() -> str:
    try:
        package = json.loads((CLIENT / "package.json").read_text(encoding="utf-8"))
        value = package["engines"]["node"]
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise PrepareError("无法读取apps/client/package.json中的Node版本约束。") from exc
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise PrepareError("前端Node版本必须是精确的x.y.z，准备器不会猜测版本范围。")
    return value


def prepare_node_runtime(npm_version: str, node_version: str) -> tuple[str, bool]:
    expected = expected_node_version()
    if node_version == f"v{expected}":
        print(f"使用系统Node {node_version}。", flush=True)
        return expected, False
    npm = shutil.which("npm")
    assert npm is not None
    print(
        f"系统Node为{node_version}；通过npm临时运行器准备固定Node {expected}。"
        "它只存入用户npm缓存，不修改系统Node。",
        flush=True,
    )
    result = run_capture(
        [npm, "exec", "--yes", f"--package=node@{expected}", "--", "node", "--version"],
        cwd=CLIENT,
        timeout=300,
    )
    if result.returncode or result.stdout.strip() != f"v{expected}":
        detail = (result.stderr or result.stdout).strip()
        raise PrepareError(
            f"无法从npm缓存取得固定Node {expected}。检查npm registry/网络后重试。\n{detail}"
        )
    print(f"已验证npm缓存运行时：Node {result.stdout.strip()}（npm {npm_version}）。", flush=True)
    return expected, True


def npm_command(args: list[str], *, use_cached_node: bool) -> list[str]:
    npm = shutil.which("npm")
    assert npm is not None
    if use_cached_node:
        return [
            npm,
            "exec",
            "--yes",
            f"--package=node@{expected_node_version()}",
            "--",
            "npm",
            *args,
        ]
    return [npm, *args]


def node_platform_info(use_cached_node: bool) -> tuple[str, str, str | None]:
    expression = (
        "JSON.stringify({platform:process.platform,architecture:process.arch,"
        "libc:process.report?.getReport?.().header?.glibcVersionRuntime?"
        "'glibc':(process.platform==='linux'?'musl':null)})"
    )
    try:
        output = version_output(
            npm_command(["exec", "--", "node", "-p", expression], use_cached_node=use_cached_node),
            cwd=CLIENT,
        )
        info = json.loads(output)
        platform_name = info["platform"]
        architecture = info["architecture"]
        libc = info.get("libc")
    except (PrepareError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise PrepareError("无法读取固定Node运行时的平台信息，拒绝复用前端依赖缓存。") from exc
    if not isinstance(platform_name, str) or not isinstance(architecture, str):
        raise PrepareError("固定Node运行时返回了无效的平台信息。")
    if libc is not None and not isinstance(libc, str):
        raise PrepareError("固定Node运行时返回了无效的libc信息。")
    return platform_name, architecture, libc


def prepare_python() -> None:
    venv = ROOT / ".venv"
    if venv.is_symlink():
        raise PrepareError(f"拒绝修改符号链接：{venv}")
    run_step(
        "按uv.lock准备仓库本地Python环境（不安装可选模型/测试依赖）",
        [
            "uv",
            "sync",
            "--locked",
            "--no-default-groups",
            "--inexact",
            "--python",
            sys.executable,
        ],
        cwd=ROOT,
    )


def prepare_client(npm_version: str, node_version: str, use_cached_node: bool) -> None:
    node_modules = CLIENT / "node_modules"
    dist = CLIENT / "dist"
    for path in (node_modules, dist):
        if path.is_symlink():
            raise PrepareError(f"拒绝重建符号链接：{path}")

    package_lock = CLIENT / "package-lock.json"
    package_json = CLIENT / "package.json"
    lock_digest = hashlib.sha256(
        package_json.read_bytes() + b"\0" + package_lock.read_bytes()
    ).hexdigest()
    install_state_path = node_modules / ".vka-prepare-install.json"
    if install_state_path.is_symlink():
        raise PrepareError(f"拒绝读取符号链接状态文件：{install_state_path}")
    install_state = read_state(install_state_path)
    expected_install_state = make_install_state(lock_digest, node_version, npm_version)
    vite = node_modules / ".bin/vite"
    tsc = node_modules / ".bin/tsc"
    try:
        lock_data = json.loads(package_lock.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise PrepareError("无法读取apps/client/package-lock.json。") from exc
    platform_name, architecture, libc = node_platform_info(use_cached_node)
    platform_optional_digest = platform_optional_packages_digest(
        lock_data,
        node_modules,
        platform_name=platform_name,
        architecture=architecture,
        libc=libc,
    )
    expected_install_state = make_install_state(
        lock_digest, node_version, npm_version, platform_optional_digest
    )
    install_valid = install_state == expected_install_state and vite.is_file()
    if install_valid:
        ls = subprocess.run(
            npm_command(
                [
                    "ls",
                    "--depth=0",
                    "--include=dev",
                    "--include=optional",
                    "--json",
                ],
                use_cached_node=use_cached_node,
            ),
            cwd=CLIENT,
            env=child_environment(),
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        install_valid = ls.returncode == 0
    if install_valid and platform_optional_digest is None:
        missing_platform_packages = missing_platform_optional_packages(
            lock_data,
            node_modules,
            platform_name=platform_name,
            architecture=architecture,
            libc=libc,
        )
        print(
            "当前平台的锁定可选依赖缺失，将重装："
            + ", ".join(missing_platform_packages),
            flush=True,
        )
        install_valid = False
    elif install_state == make_install_state(lock_digest, node_version, npm_version, None) and (
        platform_optional_digest is not None
    ):
        print("旧版依赖回执缺少当前平台包完整性摘要，将重装。", flush=True)
        install_valid = False
    installed_now = not install_valid
    if installed_now:
        run_step(
            "按package-lock.json安装仓库本地前端依赖",
            npm_command(
                ["ci", "--include=dev", "--include=optional"],
                use_cached_node=use_cached_node,
            ),
            cwd=CLIENT,
        )
        if not vite.is_file() or not tsc.is_file():
            raise PrepareError("npm ci完成但缺少Vite或TypeScript命令；检查安装输出后重试。")
        platform_optional_digest = platform_optional_packages_digest(
            lock_data,
            node_modules,
            platform_name=platform_name,
            architecture=architecture,
            libc=libc,
        )
        if platform_optional_digest is None:
            missing_platform_packages = missing_platform_optional_packages(
                lock_data,
                node_modules,
                platform_name=platform_name,
                architecture=architecture,
                libc=libc,
            )
            raise PrepareError(
                "npm ci后当前平台的锁定可选依赖仍缺失："
                + ", ".join(missing_platform_packages)
                + "；检查npm安装日志后重试。"
            )
        expected_install_state = make_install_state(
            lock_digest, node_version, npm_version, platform_optional_digest
        )
    else:
        print("跳过npm ci：锁文件、固定Node/npm版本和已安装依赖均匹配。", flush=True)

    source_digest = tree_digest(CLIENT, exclude_top_level=EXCLUDED_CLIENT_DIRS)
    dist_sensitive_file = find_sensitive_build_file(dist)
    if dist_sensitive_file is not None:
        print(
            "dist中存在旧环境或npm配置文件；仅按文件名发现，跳过摘要并强制清理重建。",
            flush=True,
        )
    dist_digest = None if dist_sensitive_file else tree_digest(dist)
    cache_dir = node_modules / ".cache"
    build_state_path = cache_dir / "vka-trial-build.json"
    if cache_dir.is_symlink() or build_state_path.is_symlink():
        raise PrepareError(f"拒绝读取符号链接构建状态路径：{build_state_path}")
    build_state = read_state(build_state_path)
    build_is_current = (
        not installed_now
        and dist_sensitive_file is None
        and source_digest is not None
        and dist_digest is not None
        and build_state
        == {
            "source_sha256": source_digest,
            "dist_sha256": dist_digest,
            "node_version": node_version,
            "npm_version": npm_version,
        }
    )
    if not build_is_current:
        ensure_safe_vite_write_dirs(node_modules)
        run_step(
            "构建本机模拟试用前端",
            npm_command(
                ["run", "build", "--", "--emptyOutDir"],
                use_cached_node=use_cached_node,
            ),
            cwd=CLIENT,
        )
        residual_sensitive_file = find_sensitive_build_file(dist)
        if residual_sensitive_file is not None:
            raise PrepareError(
                f"构建产物仍含环境或npm配置文件 {residual_sensitive_file.relative_to(dist)}；"
                "拒绝将其作为模拟试用页面发布。"
            )
        dist_digest = tree_digest(dist)
        if dist_digest is None:
            raise PrepareError("前端构建成功回执后仍找不到dist目录。")
        if installed_now:
            write_state(install_state_path, expected_install_state)
        write_state(
            build_state_path,
            {
                "source_sha256": source_digest,
                "dist_sha256": dist_digest,
                "node_version": node_version,
                "npm_version": npm_version,
            },
        )
    else:
        print("跳过前端构建：客户端源码和dist摘要均未变化。", flush=True)


def verify_trial_preflight() -> None:
    python = ROOT / ".venv/bin/python"
    if not python.is_file():
        raise PrepareError("uv sync后没有得到仓库本地.venv/bin/python。")
    result = subprocess.run(
        [str(python), "-I", str(ROOT / "scripts/try_mvp.py"), "--check", "--json"],
        cwd=ROOT,
        env=child_environment(),
        text=True,
        capture_output=True,
        check=False,
    )
    if result.stdout:
        print(result.stdout.strip(), flush=True)
    if result.returncode:
        if result.stderr:
            print(result.stderr.strip(), file=sys.stderr, flush=True)
        raise PrepareError("最后的模拟试用预检未通过；没有启动服务或访问模拟工作区。")
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise PrepareError("模拟试用预检未返回有效JSON。") from exc
    if report.get("ready") is not True:
        raise PrepareError("模拟试用预检返回ready=false。")


def prepare() -> None:
    reject_symlink_paths(
        (ROOT / "apps", CLIENT, ROOT / ".venv", CLIENT / "node_modules", CLIENT / "dist")
    )
    if not (ROOT / "uv.lock").is_file() or not (CLIENT / "package-lock.json").is_file():
        raise PrepareError("请从完整的voice-knowledge-assistant Git检出根目录运行本命令。")

    ensure_no_vite_environment_files()

    npm_version, node_version = required_tools()
    check_postgres17()
    node_version, use_cached_node = prepare_node_runtime(npm_version, node_version)
    prepare_python()
    prepare_client(npm_version, node_version, use_cached_node)
    verify_trial_preflight()
    print(
        "\n模拟试用已准备好。现可运行 ./打开保留模拟试用.command；"
        "本次准备没有启动服务、创建或读取工作区。",
        flush=True,
    )


def main() -> int:
    try:
        prepare()
    except PrepareError as exc:
        print(f"准备失败：{exc}", file=sys.stderr, flush=True)
        return 2
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"准备失败：{exc}。检查当前步骤后可安全重试。", file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
