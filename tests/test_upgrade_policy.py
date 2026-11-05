from copy import deepcopy

import pytest
from vka_core.upgrade_policy import validate_upgrade

PROJECT = "voice-knowledge-assistant"
HASH = "a" * 64
OTHER = "b" * 64


def entry(digest=HASH, size=1):
    return {"sha256": digest, "bytes": size}


def inputs():
    old = {
        "assets": entry(),
        "web": {"index.html": entry()},
        "installed": {PROJECT: "0.26.0", "external": "1.2"},
        "python": "3.11.9",
        "launcher": entry(),
        "snapshot_helper": entry(),
        "pyproject": entry(),
        "uv_lock": entry(),
    }
    new = deepcopy(old)
    new["installed"][PROJECT] = "0.27.0"
    resources = {"vka_core/migrations/001.sql": HASH, "vka_core/example.py": HASH}
    return ["0.26.0", "0.27.0", old, new, resources, deepcopy(resources)]


def check(args):
    return validate_upgrade(*args)


def test_allowed_changes_are_sorted_and_exact():
    args = inputs()
    for key in ("launcher", "pyproject", "uv_lock"):
        args[3][key] = entry(OTHER)
    args[3]["web"]["index.html"] = entry(OTHER)
    args[5]["vka_core/example.py"] = OTHER
    args[5]["vka_api/new.py"] = HASH
    assert check(args) == {
        "source_version": "0.26.0",
        "target_version": "0.27.0",
        "allowed_changes": [
            "installed",
            "launcher",
            "pyproject",
            "python_resources",
            "uv_lock",
            "web",
        ],
        "restore_hold": True,
        "external_reconciliation_required": True,
    }


@pytest.mark.parametrize("source", ["0.22.0", "0.23.0", "0.24.0", "0.25.0", "0.26.0"])
def test_published_sources(source):
    args = inputs()
    args[0] = args[2]["installed"][PROJECT] = source
    assert check(args)["allowed_changes"] == ["installed"]


@pytest.mark.parametrize(
    "source,target",
    [
        ("0.22.1", "0.27.0"),
        ("0.21.0", "0.27.0"),
        ("0.26.0", "0.26.0"),
        ("0.26.0", "0.25.9"),
        ("0.26.0", "1.0.0"),
        ("0.26.0", "0.027.0"),
        ("0.26.0", "0.27.0rc1"),
        ("0.26.0", "0.27.0+local"),
        ("0.26.0", True),
        ("0.26.0", "0.27"),
    ],
)
def test_invalid_or_unsupported_versions(source, target):
    args = inputs()
    args[:2] = [source, target]
    with pytest.raises(ValueError, match="^(invalid_version|unsupported_version_change)$"):
        check(args)


def test_very_large_formal_target_does_not_leak_conversion_error():
    args = inputs()
    args[1] = args[3]["installed"][PROJECT] = "0." + "9" * 5000 + ".0"
    assert check(args)["target_version"] == args[1]


@pytest.mark.parametrize("side", [2, 3])
def test_artifact_and_hash_structure_are_closed(side):
    for mutate in (
        lambda a: a.update(unknown=1),
        lambda a: a.pop("assets"),
        lambda a: a["assets"].update(unknown=1),
        lambda a: a["assets"].update(bytes=True),
        lambda a: a["assets"].update(bytes=-1),
        lambda a: a["assets"].update(sha256="g" * 64),
        lambda a: a["assets"].pop("bytes"),
        lambda a: a.update(python=True),
    ):
        args = inputs()
        mutate(args[side])
        with pytest.raises(
            ValueError, match="^(invalid_artifacts|invalid_hash_entry|invalid_python)$"
        ):
            check(args)


@pytest.mark.parametrize(
    "path", ["/index.html", "../x", "x/../y", "x//y", "./x", "x\\y", "x\x00y", ""]
)
def test_reject_bad_web_paths(path):
    args = inputs()
    args[3]["web"][path] = entry()
    with pytest.raises(ValueError, match="^invalid_web$"):
        check(args)


def test_web_limits_and_index():
    for web in (
        {},
        {"other": entry()},
        {"index.html": entry(size=64 * 1024**2 + 1)},
        {"index.html": entry(), **{f"{n}.js": entry() for n in range(512)}},
    ):
        args = inputs()
        args[3]["web"] = web
        with pytest.raises(ValueError, match="^invalid_web$"):
            check(args)
    args = inputs()
    args[3]["web"] = {"index.html": entry(size=64 * 1024**2)}
    assert "web" in check(args)["allowed_changes"]


@pytest.mark.parametrize(
    "mutation,code",
    [
        (lambda a: a[2]["installed"].pop(PROJECT), "invalid_installed"),
        (lambda a: a[3]["installed"].update(external=""), "invalid_installed"),
        (lambda a: a[3]["installed"].update(external=True), "invalid_installed"),
        (lambda a: a[3]["installed"].pop("external"), "external_packages_changed"),
        (lambda a: a[3]["installed"].update(extra="1"), "external_packages_changed"),
        (lambda a: a[3]["installed"].update(external="2"), "external_packages_changed"),
        (lambda a: a[2]["installed"].update({PROJECT: "0.25.0"}), "project_version_mismatch"),
        (lambda a: a[3]["installed"].update({PROJECT: "0.28.0"}), "project_version_mismatch"),
        (lambda a: a[3].update(assets=entry(OTHER)), "immutable_artifact_changed"),
        (lambda a: a[3].update(snapshot_helper=entry(OTHER)), "immutable_artifact_changed"),
        (lambda a: a[3].update(python="3.11.10"), "immutable_artifact_changed"),
    ],
)
def test_forbidden_artifact_changes(mutation, code):
    args = inputs()
    mutation(args)
    with pytest.raises(ValueError, match=f"^{code}$"):
        check(args)


@pytest.mark.parametrize(
    "path",
    [
        "/vka_core/a.py",
        "vka_core/../a.py",
        "vka_core//a.py",
        "vka_core/a.txt",
        "other/a.py",
        "vka_core",
        "vka_core/a\\b.py",
    ],
)
def test_invalid_resource_paths(path):
    args = inputs()
    args[5][path] = HASH
    with pytest.raises(ValueError, match="^invalid_resources$"):
        check(args)


@pytest.mark.parametrize(
    "replacement",
    [
        {},
        {"vka_core/a.py": HASH},
        {"vka_core/migrations/001.sql": OTHER},
        {"vka_core/migrations/002.sql": HASH},
        {"vka_core/migrations/001.sql": HASH, "vka_api/extra.sql": HASH},
    ],
)
def test_sql_missing_or_changed_is_rejected(replacement):
    args = inputs()
    args[5] = replacement
    with pytest.raises(ValueError, match="^(invalid_resources|sql_resources_changed)$"):
        check(args)


def test_python_resources_may_be_added_removed_or_changed():
    args = inputs()
    del args[5]["vka_core/example.py"]
    args[5]["vka_worker/new.py"] = OTHER
    assert check(args)["allowed_changes"] == ["installed", "python_resources"]


@pytest.mark.parametrize("value", [None, True, 1, "x" * 64, "a" * 63, {"sha256": HASH}])
def test_invalid_resource_digest(value):
    args = inputs()
    args[5]["vka_core/example.py"] = value
    with pytest.raises(ValueError, match="^invalid_resources$"):
        check(args)
