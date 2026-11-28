import importlib.util
import os
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).parents[1] / "scripts/prepare_trial.py"
SPEC = importlib.util.spec_from_file_location("prepare_trial", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
PREPARE_TRIAL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PREPARE_TRIAL)

PrepareError = PREPARE_TRIAL.PrepareError
read_state = PREPARE_TRIAL.read_state
tree_digest = PREPARE_TRIAL.tree_digest
write_state = PREPARE_TRIAL.write_state
child_environment = PREPARE_TRIAL.child_environment
ensure_no_vite_environment_files = PREPARE_TRIAL.ensure_no_vite_environment_files
reject_symlink_paths = PREPARE_TRIAL.reject_symlink_paths
ensure_safe_vite_write_dirs = PREPARE_TRIAL.ensure_safe_vite_write_dirs
find_sensitive_build_file = PREPARE_TRIAL.find_sensitive_build_file
make_install_state = PREPARE_TRIAL.make_install_state
missing_platform_optional_packages = PREPARE_TRIAL.missing_platform_optional_packages
platform_optional_packages_digest = PREPARE_TRIAL.platform_optional_packages_digest


def test_tree_digest_is_stable_and_changes_with_file_contents(tmp_path: Path):
    root = tmp_path / "client"
    root.mkdir()
    source = root / "src/main.ts"
    source.parent.mkdir()
    source.write_text("const value = 1;", encoding="utf-8")

    first = tree_digest(root)
    assert tree_digest(root) == first

    source.write_text("const value = 2;", encoding="utf-8")
    assert tree_digest(root) != first

    source.chmod(0o644)
    before_mode_change = tree_digest(root)
    source.chmod(0o755)
    assert tree_digest(root) != before_mode_change


def test_tree_digest_skips_generated_directories(tmp_path: Path):
    root = tmp_path / "client"
    (root / "src").mkdir(parents=True)
    (root / "node_modules").mkdir()
    (root / "dist").mkdir()
    (root / "src/main.ts").write_text("source", encoding="utf-8")
    (root / "node_modules/pkg.js").write_text("generated dependency", encoding="utf-8")
    (root / "dist/index.html").write_text("generated build", encoding="utf-8")

    digest = tree_digest(root, exclude_top_level={"node_modules", "dist"})
    (root / "node_modules/pkg.js").write_text("changed dependency", encoding="utf-8")
    (root / "dist/index.html").write_text("changed build", encoding="utf-8")

    assert tree_digest(root, exclude_top_level={"node_modules", "dist"}) == digest


def test_tree_digest_skips_local_environment_and_npm_config(tmp_path: Path):
    root = tmp_path / "client"
    root.mkdir()
    (root / "src.ts").write_text("source", encoding="utf-8")
    env_file = root / ".ENV.LOCAL"
    npm_config = root / ".NPMRC"
    env_file.write_text("DEEPSEEK_API_KEY=first-secret", encoding="utf-8")
    npm_config.write_text("//registry.example/:_authToken=first-token", encoding="utf-8")

    digest = tree_digest(root)
    env_file.write_text("DEEPSEEK_API_KEY=second-secret", encoding="utf-8")
    npm_config.write_text("//registry.example/:_authToken=second-token", encoding="utf-8")

    assert tree_digest(root) == digest


def test_tree_digest_rejects_symlinks(tmp_path: Path):
    root = tmp_path / "client"
    root.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    (root / "outside-link").symlink_to(target)

    with pytest.raises(PrepareError, match="符号链接"):
        tree_digest(root)


def test_reject_symlink_paths_catches_apps_parent(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "apps").symlink_to(outside, target_is_directory=True)

    with pytest.raises(PrepareError, match="符号链接"):
        reject_symlink_paths((repo / "apps", repo / "apps/client"))


def test_state_write_is_atomic_and_readable(tmp_path: Path):
    path = tmp_path / "node_modules/.cache/state.json"
    expected = {"source_sha256": "abc", "node_version": "24.22.2"}

    write_state(path, expected)

    assert read_state(path) == expected
    assert sorted(item.name for item in path.parent.iterdir()) == ["state.json"]


def test_state_read_rejects_symlink(tmp_path: Path):
    target = tmp_path / "outside.json"
    target.write_text('{"ready": true}', encoding="utf-8")
    state = tmp_path / "state.json"
    state.symlink_to(target)

    with pytest.raises(PrepareError, match="符号链接"):
        read_state(state)


def test_state_read_rejects_fifo(tmp_path: Path):
    state = tmp_path / "state.fifo"
    os.mkfifo(state)

    with pytest.raises(PrepareError, match="非普通状态文件"):
        read_state(state)


def test_state_write_rejects_symlink_parent(tmp_path: Path):
    target = tmp_path / "real-cache"
    target.mkdir()
    cache = tmp_path / "cache-link"
    cache.symlink_to(target, target_is_directory=True)

    with pytest.raises(PrepareError, match="符号链接"):
        write_state(cache / "state.json", {"ready": True})


def test_child_process_environment_excludes_secret_and_redirect_variables(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "dummy-model-key")
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "/tmp/outside-venv")
    monkeypatch.setenv("NODE_ENV", "production")

    env = child_environment()

    assert "DEEPSEEK_API_KEY" not in env
    assert "UV_PROJECT_ENVIRONMENT" not in env
    assert "NODE_ENV" not in env
    assert "HOME" in env


@pytest.mark.parametrize("name", [".env.local", ".ENV.LOCAL"])
def test_vite_build_env_files_are_rejected_without_reading(
    tmp_path: Path, monkeypatch, name: str
):
    client = tmp_path / "client"
    secret = client / "public" / name
    secret.parent.mkdir(parents=True)
    secret.write_text("DEEPSEEK_API_KEY=do-not-read", encoding="utf-8")
    monkeypatch.setattr(PREPARE_TRIAL, "CLIENT", client)

    with pytest.raises(PrepareError, match="不会读取其内容"):
        ensure_no_vite_environment_files()


@pytest.mark.parametrize("name", [".npmrc", ".NPMRC"])
@pytest.mark.parametrize("directory", ["public", "PUBLIC"])
def test_public_npm_config_is_rejected(
    tmp_path: Path, monkeypatch, name: str, directory: str
):
    client = tmp_path / "client"
    config = client / directory / name
    config.parent.mkdir(parents=True)
    config.write_text("//registry.example/:_authToken=do-not-read", encoding="utf-8")
    monkeypatch.setattr(PREPARE_TRIAL, "CLIENT", client)

    with pytest.raises(PrepareError, match="配置文件"):
        ensure_no_vite_environment_files()


@pytest.mark.parametrize("name", [".env.local", ".npmrc", ".ENV.LOCAL", ".NPMRC"])
def test_dist_sensitive_file_is_found_by_name_only(tmp_path: Path, name: str):
    dist = tmp_path / "dist"
    dist.mkdir()
    secret = dist / name
    secret.write_text("DEEPSEEK_API_KEY=do-not-read", encoding="utf-8")

    assert find_sensitive_build_file(dist) == secret


def test_missing_current_platform_optional_dependency_invalidates_install(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    lock = {
        "packages": {
            "node_modules/@scope/binding-darwin-arm64": {
                "optional": True,
                "os": ["darwin"],
                "cpu": ["arm64"],
            },
            "node_modules/@scope/binding-linux-x64": {
                "optional": True,
                "os": ["linux"],
                "cpu": ["x64"],
            },
        }
    }

    assert missing_platform_optional_packages(
        lock, node_modules, platform_name="darwin", architecture="arm64", libc=None
    ) == ["@scope/binding-darwin-arm64"]

    package = node_modules / "@scope/binding-darwin-arm64/package.json"
    package.parent.mkdir(parents=True)
    package.write_text('{"name":"@scope/binding-darwin-arm64"}', encoding="utf-8")
    assert missing_platform_optional_packages(
        lock, node_modules, platform_name="darwin", architecture="arm64", libc=None
    ) == []


def test_platform_optional_dependency_respects_libc_and_negative_constraints(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    lock = {
        "packages": {
            "node_modules/binding-glibc": {
                "optional": True,
                "os": ["linux"],
                "cpu": ["x64"],
                "libc": ["glibc"],
            },
            "node_modules/not-darwin": {
                "optional": True,
                "os": ["!darwin"],
                "cpu": ["x64"],
            },
        }
    }

    assert missing_platform_optional_packages(
        lock, node_modules, platform_name="linux", architecture="x64", libc="musl"
    ) == ["not-darwin"]


def test_platform_optional_digest_detects_missing_package_payload_file(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    package = node_modules / "@scope/native-darwin-arm64"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"name":"native"}', encoding="utf-8")
    payload = package / "lib/tsc"
    payload.parent.mkdir()
    payload.write_text("compiler", encoding="utf-8")
    lock = {
        "packages": {
            "node_modules/@scope/native-darwin-arm64": {
                "optional": True,
                "os": ["darwin"],
                "cpu": ["arm64"],
            }
        }
    }

    before = platform_optional_packages_digest(
        lock, node_modules, platform_name="darwin", architecture="arm64", libc=None
    )
    payload.unlink()
    after = platform_optional_packages_digest(
        lock, node_modules, platform_name="darwin", architecture="arm64", libc=None
    )

    assert before is not None
    assert after != before
    assert missing_platform_optional_packages(
        lock, node_modules, platform_name="darwin", architecture="arm64", libc=None
    ) == []


def test_legacy_install_receipt_is_invalidated_by_profile_version():
    legacy = {
        "package_lock_sha256": "lock-hash",
        "node_version": "24.22.2",
        "npm_version": "10.9.2",
    }

    assert make_install_state("lock-hash", "24.22.2", "10.9.2") != legacy


def test_vite_write_directory_rejects_symlink_and_nested_links(tmp_path: Path):
    node_modules = tmp_path / "node_modules"
    node_modules.mkdir()
    external = tmp_path / "outside"
    external.mkdir()
    (node_modules / ".vite-temp").symlink_to(external, target_is_directory=True)

    with pytest.raises(PrepareError, match="符号链接Vite写入目录"):
        ensure_safe_vite_write_dirs(node_modules)

    (node_modules / ".vite-temp").unlink()
    cache = node_modules / ".vite"
    cache.mkdir()
    (cache / "outside-link").symlink_to(external, target_is_directory=True)
    with pytest.raises(PrepareError, match="含链接或特殊文件"):
        ensure_safe_vite_write_dirs(node_modules)
