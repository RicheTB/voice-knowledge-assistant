"""Pure, fail-closed policy for explicitly requested versioned restores."""

import re

_HASH = re.compile(r"[0-9a-fA-F]{64}\Z")
_VERSION = re.compile(r"0\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
_KEYS = frozenset(
    {"assets", "web", "installed", "python", "launcher", "snapshot_helper", "pyproject", "uv_lock"}
)
_PROJECT = "voice-knowledge-assistant"


def _version(value):
    if type(value) is not str or not (match := _VERSION.fullmatch(value)):
        raise ValueError("invalid_version")
    return tuple((len(part), part) for part in match.groups())


def _hash_entry(value):
    if (
        type(value) is not dict
        or set(value) != {"sha256", "bytes"}
        or type(value["sha256"]) is not str
        or not _HASH.fullmatch(value["sha256"])
        or type(value["bytes"]) is not int
        or value["bytes"] < 0
    ):
        raise ValueError("invalid_hash_entry")


def _path(value):
    return (
        type(value) is str
        and bool(value)
        and "\\" not in value
        and "\x00" not in value
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def _artifacts(value):
    if type(value) is not dict or set(value) != _KEYS:
        raise ValueError("invalid_artifacts")
    for key in ("assets", "launcher", "snapshot_helper", "pyproject", "uv_lock"):
        _hash_entry(value[key])
    web = value["web"]
    if type(web) is not dict or not web or len(web) > 512 or "index.html" not in web:
        raise ValueError("invalid_web")
    total = 0
    for path, entry in web.items():
        if not _path(path):
            raise ValueError("invalid_web")
        _hash_entry(entry)
        total += entry["bytes"]
    if total > 64 * 1024**2:
        raise ValueError("invalid_web")
    installed = value["installed"]
    if (
        type(installed) is not dict
        or _PROJECT not in installed
        or any(
            type(name) is not str
            or not name.strip()
            or type(version) is not str
            or not version.strip()
            for name, version in installed.items()
        )
    ):
        raise ValueError("invalid_installed")
    if type(value["python"]) is not str or not value["python"].strip():
        raise ValueError("invalid_python")


def _resources(value):
    # resources() emits relative package paths mapped directly to SHA-256 strings.
    if type(value) is not dict or not value:
        raise ValueError("invalid_resources")
    if any(
        not _path(path)
        or path.split("/")[0] not in {"vka_core", "vka_api", "vka_worker"}
        or len(path.split("/")) < 2
        or not path.endswith((".py", ".sql"))
        or type(digest) is not str
        or not _HASH.fullmatch(digest)
        for path, digest in value.items()
    ):
        raise ValueError("invalid_resources")


def validate_upgrade(
    source_version, target_version, old_artifacts, new_artifacts, old_resources, new_resources
):
    """Validate immutable prerequisites and report the explicitly permitted differences.

    Codes in ValueError are static and contain no input or private information.
    """
    source, target = _version(source_version), _version(target_version)
    if source_version not in {"0.22.0", "0.23.0", "0.24.0", "0.25.0", "0.26.0"} or target <= source:
        raise ValueError("unsupported_version_change")
    _artifacts(old_artifacts)
    _artifacts(new_artifacts)
    _resources(old_resources)
    _resources(new_resources)
    old_installed, new_installed = old_artifacts["installed"], new_artifacts["installed"]
    if old_installed[_PROJECT] != source_version or new_installed[_PROJECT] != target_version:
        raise ValueError("project_version_mismatch")
    if {k: v for k, v in old_installed.items() if k != _PROJECT} != {
        k: v for k, v in new_installed.items() if k != _PROJECT
    }:
        raise ValueError("external_packages_changed")
    for key in ("assets", "python", "snapshot_helper"):
        if old_artifacts[key] != new_artifacts[key]:
            raise ValueError("immutable_artifact_changed")
    old_sql = {k: v for k, v in old_resources.items() if k.endswith(".sql")}
    new_sql = {k: v for k, v in new_resources.items() if k.endswith(".sql")}
    if not old_sql or not new_sql or old_sql != new_sql:
        raise ValueError("sql_resources_changed")
    changes = ["installed"]
    changes.extend(
        key
        for key in ("launcher", "pyproject", "uv_lock", "web")
        if old_artifacts[key] != new_artifacts[key]
    )
    if old_resources != new_resources:
        changes.append("python_resources")
    changes.sort()
    return {
        "source_version": source_version,
        "target_version": target_version,
        "allowed_changes": changes,
        "restore_hold": True,
        "external_reconciliation_required": True,
    }
