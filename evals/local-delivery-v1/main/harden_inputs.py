from pathlib import Path
p=Path('/Users/zyb/Desktop/mcp/voice-knowledge-assistant/scripts/local_mvp.py');s=p.read_text()
s=s.replace('FORMAT = 1','FORMAT = 2',1)
s=s.replace('    "ready",\n}', '    "ready",\n    "pg_config",\n    "prerequisites",\n}',1)
a=s.index('@contextmanager\ndef locked')
s=s[:a]+'''def public_hash(path, limit=64 * 1024**2):
    path = absolute(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            fail("artifact_file_invalid")
        h, count = hashlib.sha256(), 0
        while block := stream.read(1024**2):
            count += len(block)
            if count > limit:
                fail("artifact_file_limit")
            h.update(block)
    return {"sha256": h.hexdigest(), "bytes": count}


def artifact_state(c):
    """Bind required public model/build/lock/launcher bytes; no secrets or data files."""
    from vka_core.embedding_eval import ASSETS_SHA256
    assets = public_hash(Path(c["assets"]), 1024**2)
    if assets["sha256"] != ASSETS_SHA256:
        fail("unverified_model_manifest")
    root, web, total = absolute(c["web_dist"]), {}, 0
    for path in sorted(root.rglob("*")):
        absolute(path)
        if path.is_file():
            item = public_hash(path, 16 * 1024**2)
            total += item["bytes"]
            web[str(path.relative_to(root))] = item
            if len(web) > 512 or total > 64 * 1024**2:
                fail("web_artifact_limit")
    if "index.html" not in web:
        fail("web_build_missing")
    checkout = Path(__file__).resolve().parents[1]
    installed = {name: version(name) for name in (
        "voice-knowledge-assistant", "fastapi", "uvicorn", "psycopg", "psycopg-binary",
        "redis", "jieba", "openai-agents", "httpx", "pypdf", "onnxruntime", "tokenizers", "numpy")}
    return {"assets": assets, "web": web, "installed": installed,
            "python": sys.version.split()[0], "launcher": public_hash(Path(__file__)),
            "pyproject": public_hash(checkout / "pyproject.toml"),
            "uv_lock": public_hash(checkout / "uv.lock")}


def pg_configuration(root):
    return {name: sha_file(root / "pgdata" / name, 1024**2)["sha256"] for name in
            ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf")}


'''+s[a:]
s=s.replace('    private(root / "postgres.log")\n    expected_settings', '''    private(root / "postgres.log")
    if pg_configuration(root) != c["pg_config"]:
        fail("postgres_config_changed")
    if (root / "pgdata/standby.signal").exists() or (root / "pgdata/recovery.signal").exists():
        fail("unexpected_physical_recovery")
    expected_settings''',1)
s=s.replace('        "port": "5432",\n    }','''        "port": "5432",
        "data_directory": str(root / "pgdata"),
        "config_file": str(root / "pgdata/postgresql.conf"),
        "hba_file": str(root / "pgdata/pg_hba.conf"),
        "ident_file": str(root / "pgdata/pg_ident.conf"),
        "external_pid_file": "",
        "logging_collector": "off",
        "archive_mode": "off",
        "restore_command": "",
        "shared_preload_libraries": "",
    }''',1)
s=s.replace('    started = False\n    attempted = False','''    if verify:
        control = run_command([binary(c, "pg_controldata"), "-D", str(root / "pgdata")])
        identity = [line.split(":", 1)[1].strip() for line in control.decode().splitlines()
                    if line.startswith("Database system identifier:")]
        if identity != [c["system_id"]]:
            fail("database_identity_mismatch")
    started = False
    attempted = False''',1)
s=s.replace('for name in ("initdb", "pg_ctl", "pg_dump", "pg_restore"):', 'for name in ("initdb", "pg_ctl", "pg_dump", "pg_restore", "pg_controldata"):')
s=s.replace('    c = dict(c, format=FORMAT, uid=os.getuid(), root=str(root), system_id="0", ready=False)','''    c = dict(c, format=FORMAT, uid=os.getuid(), root=str(root), system_id="0", ready=False,
             pg_config={}, prerequisites=artifact_state(c))''')
s=s.replace('    os.close(fd)\n    return c\n','''    os.close(fd)
    c["pg_config"] = pg_configuration(root)
    update_config(root, c)
    return c
''',1)
s=s.replace('            validate_inputs(c)\n            env, token','''            private(root / "runs", directory=True)
            private(root / "redis", directory=True)
            validate_inputs(c)
            if artifact_state(c) != c["prerequisites"]:
                fail("runtime_artifacts_changed")
            env, token''',1)
s=s.replace('        c = config(root)\n        if not out.parent.is_dir()', '''        c = config(root)
        if artifact_state(c) != c["prerequisites"]:
            fail("runtime_artifacts_changed")
        if not out.parent.is_dir()''',1)
s=s.replace('            "resources": resources(),','            "resources": resources(),\n            "artifacts": c["prerequisites"],',1)
s=s.replace('        "resources",\n        "elapsed_seconds",','        "resources",\n        "artifacts",\n        "elapsed_seconds",',1)
s=s.replace('    validate_inputs(c, model=False)\n    started', '''    validate_inputs(c, model=True)
    if artifact_state(c) != meta["artifacts"]:
        fail("restore_artifacts_changed")
    started''',1)
p.write_text(s)
