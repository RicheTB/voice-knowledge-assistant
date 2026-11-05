"""Catalog and exact-row regression probes on a fresh owned PG17 only.

Opt in: DEV015_SNAPSHOT_PG=1 .venv/bin/python -B -m pytest -p no:cacheprovider
tests/test_pg_snapshot.py. No supplied/ambient DSN is used. All database objects
belong to our new cluster; mutations below are synthetic schema fault injection.
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "backup_catalog_test", ROOT / "scripts" / "verify_backup_restore.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sibling_helper_loads_under_isolated_python():
    code = """
import importlib.util, json, pathlib, sys
path = pathlib.Path(sys.argv[1])
spec = importlib.util.spec_from_file_location('isolated_backup', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
helper = module.load_snapshot_helper()
assert callable(helper.snapshot_catalog)
assert str(path.parent) not in sys.path
print(json.dumps({'helper_sha256': helper.source_sha256}))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            code,
            str(ROOT / "scripts" / "verify_backup_restore.py"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    tool = _load_tool()
    assert json.loads(result.stdout)["helper_sha256"] == tool.digest_file(tool.SNAPSHOT_HELPER)


@pytest.fixture(scope="module")
def cluster():
    if os.environ.get("DEV015_SNAPSHOT_PG") != "1":
        pytest.skip("Explicit DEV015_SNAPSHOT_PG=1 creates a NEW private PG17 cluster")
    tool = _load_tool()
    evidence = Path("/private/tmp/vka-dev015-backup-f3")
    evidence.mkdir(mode=0o700, exist_ok=True)
    tool.real_directory(evidence)
    assert evidence.stat().st_uid == os.getuid()
    run_root = Path(tempfile.mkdtemp(prefix="test-", dir=evidence))
    config = run_root / "config"
    config.mkdir(mode=0o700)
    for name in ("passfile", "servicefile"):
        (config / name).touch(mode=0o600)
    parent_env = dict(os.environ)
    env = tool.clean_environment(parent_env)
    env.update(
        DEV015_WORK_DIR=str(config),
        PGPASSFILE=str(config / "passfile"),
        PGSERVICEFILE=str(config / "servicefile"),
        PGSYSCONFDIR=str(config),
    )
    os.environ.clear()
    os.environ.update(env)
    owned = tool.OwnedCluster(run_root, "source", env)
    try:
        owned.start()
        owned.create_database()
        yield owned, tool
    finally:
        try:
            cleanup = owned.cleanup()
            (run_root / "cleanup.json").write_text(json.dumps(cleanup) + "\n")
        finally:
            os.environ.clear()
            os.environ.update(parent_env)


@pytest.fixture
def catalog_db(cluster):
    owned, tool = cluster
    helper = tool.load_snapshot_helper()
    with owned.connect() as conn, conn.transaction(force_rollback=True):
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        conn.execute("CREATE SCHEMA catalog_test")
        conn.execute(
            "CREATE TABLE catalog_test.t (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
            "a int NOT NULL DEFAULT 0,b int NOT NULL DEFAULT 0,"
            "CONSTRAINT pair_unique UNIQUE(a,b),"
            "CONSTRAINT bounds CHECK ((a>=0 AND a<=512) AND (b>=0 AND b<=a)))"
        )
        conn.execute("CREATE INDEX pending ON catalog_test.t(b) WHERE a>0 AND b>0")
        conn.execute(
            "CREATE FUNCTION catalog_test.f() RETURNS integer LANGUAGE sql IMMUTABLE AS 'SELECT 17'"
        )
        conn.execute(
            "CREATE FUNCTION catalog_test.trig() RETURNS trigger LANGUAGE plpgsql "
            "AS 'BEGIN RETURN NEW; END'"
        )
        conn.execute(
            "CREATE TRIGGER keep_row BEFORE INSERT ON catalog_test.t "
            "FOR EACH ROW EXECUTE FUNCTION catalog_test.trig()"
        )
        conn.execute("CREATE VIEW catalog_test.v AS SELECT a,b FROM catalog_test.t WHERE a>=0")
        yield conn, helper


def test_check_reparse_equivalent_and_preserves_or_grouping(catalog_db):
    from psycopg import sql

    conn, helper = catalog_db
    before = helper.snapshot_catalog(conn)
    definition = conn.execute(
        "SELECT pg_get_constraintdef(oid,false) FROM pg_constraint "
        "WHERE conrelid='catalog_test.t'::regclass AND conname='bounds'"
    ).fetchone()[0]
    conn.execute("ALTER TABLE catalog_test.t DROP CONSTRAINT bounds")
    conn.execute(
        sql.SQL("ALTER TABLE catalog_test.t ADD CONSTRAINT bounds {}").format(sql.SQL(definition))
    )
    assert helper.snapshot_catalog(conn) == before
    conn.execute("ALTER TABLE catalog_test.t DROP CONSTRAINT bounds")
    conn.execute(
        "ALTER TABLE catalog_test.t ADD CONSTRAINT bounds CHECK ((a>=0 OR b>=0) AND a<=512)"
    )
    grouped = helper.snapshot_catalog(conn)
    conn.execute("ALTER TABLE catalog_test.t DROP CONSTRAINT bounds")
    conn.execute(
        "ALTER TABLE catalog_test.t ADD CONSTRAINT bounds CHECK (a>=0 OR (b>=0 AND a<=512))"
    )
    assert (
        helper.snapshot_catalog(conn)["objects"]["constraints"] != grouped["objects"]["constraints"]
    )


@pytest.mark.parametrize(
    "statement,category",
    [
        ("ALTER TABLE catalog_test.t DROP CONSTRAINT pair_unique", "constraints"),
        ("DROP INDEX catalog_test.pending", "indexes"),
        ("ALTER TABLE catalog_test.t ALTER COLUMN a DROP DEFAULT", "columns"),
        (
            "ALTER TABLE catalog_test.t ADD CONSTRAINT not_valid CHECK (b<999) NOT VALID",
            "constraints",
        ),
        (
            "CREATE OR REPLACE FUNCTION catalog_test.f() RETURNS integer LANGUAGE sql "
            "IMMUTABLE AS 'SELECT 18'",
            "functions",
        ),
        ("ALTER TABLE catalog_test.t DISABLE TRIGGER keep_row", "triggers"),
        (
            "CREATE OR REPLACE VIEW catalog_test.v AS SELECT a,b FROM catalog_test.t WHERE a>1",
            "views",
        ),
        ("CREATE SCHEMA added_schema", "schemas"),
        ("CREATE EXTENSION vector", "extensions"),
        ("ALTER SEQUENCE catalog_test.t_id_seq INCREMENT BY 7", "sequences"),
    ],
)
def test_catalog_detects_actual_schema_mutation(catalog_db, statement, category):
    conn, helper = catalog_db
    before = helper.snapshot_catalog(conn)
    conn.execute(statement)
    after = helper.snapshot_catalog(conn)
    assert before != after
    assert before["objects"][category] != after["objects"][category]


def test_constraint_validation_and_index_predicate_are_not_ignored(catalog_db):
    conn, helper = catalog_db
    conn.execute("ALTER TABLE catalog_test.t ADD CONSTRAINT nv CHECK (b<999) NOT VALID")
    before = helper.snapshot_catalog(conn)
    conn.execute("ALTER TABLE catalog_test.t VALIDATE CONSTRAINT nv")
    after = helper.snapshot_catalog(conn)
    assert before["objects"]["constraints"] != after["objects"]["constraints"]
    conn.execute("DROP INDEX catalog_test.pending")
    conn.execute("CREATE INDEX pending ON catalog_test.t(b) WHERE a>0 OR b>0")
    assert helper.snapshot_catalog(conn)["objects"]["indexes"] != after["objects"]["indexes"]


def test_snapshot_rolls_back_temp_objects_and_settings_not_caller_data(catalog_db, monkeypatch):
    conn, helper = catalog_db
    conn.execute("SET LOCAL search_path = catalog_test, public")
    conn.execute("INSERT INTO catalog_test.t(a,b) VALUES(2,1)")
    before = helper.snapshot_catalog(conn)
    assert helper.snapshot_catalog(conn) == before
    assert conn.execute("SHOW search_path").fetchone()[0] == "catalog_test, public"
    assert conn.execute("SELECT count(*) FROM catalog_test.t").fetchone()[0] == 1
    assert (
        conn.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema() "
            "AND relname LIKE 'vka_catalog_%'"
        ).fetchone()[0]
        == 0
    )

    def fail_after_temp_create(*args):
        raise RuntimeError("synthetic_normalization_failure")

    monkeypatch.setattr(helper, "_check_expression", fail_after_temp_create)
    with pytest.raises(RuntimeError, match="^synthetic_normalization_failure$"):
        helper.snapshot_catalog(conn)
    assert conn.execute("SELECT count(*) FROM catalog_test.t").fetchone()[0] == 1
    assert conn.execute("SHOW search_path").fetchone()[0] == "catalog_test, public"
    assert (
        conn.execute(
            "SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema() "
            "AND relname LIKE 'vka_catalog_%'"
        ).fetchone()[0]
        == 0
    )


def test_read_only_transaction_fails_closed(cluster):
    owned, tool = cluster
    with owned.connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        with pytest.raises(
            RuntimeError, match="^catalog_requires_read_write_transaction_for_temp_ddl$"
        ):
            tool.load_snapshot_helper().snapshot_catalog(conn)
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_high_precision_jsonb_and_numeric_inventory(cluster):
    owned, tool = cluster
    try:
        with owned.connect() as conn:
            conn.execute("CREATE TABLE public.exact_probe(payload jsonb,n numeric(30,20))")
            conn.execute(
                "INSERT INTO public.exact_probe VALUES "
                "('{\"value\":0.10000000000000000001}',0.10000000000000000001)"
            )
        before = tool.inventory(owned)
        with owned.connect() as conn:
            assert conn.execute(
                "SELECT '{\"value\":0.10000000000000000001}'::jsonb <> "
                "'{\"value\":0.10000000000000000002}'::jsonb"
            ).fetchone()[0]
            conn.execute(
                "UPDATE public.exact_probe SET payload='{\"value\":0.10000000000000000002}'"
            )
        json_changed = tool.inventory(owned)
        assert (
            json_changed["tables"]["public.exact_probe"] != before["tables"]["public.exact_probe"]
        )
        assert json_changed["catalog"] == before["catalog"]
        with owned.connect() as conn:
            conn.execute("UPDATE public.exact_probe SET n=0.10000000000000000002")
        numeric_changed = tool.inventory(owned)
        assert (
            numeric_changed["tables"]["public.exact_probe"]
            != json_changed["tables"]["public.exact_probe"]
        )
        assert numeric_changed["catalog"] == before["catalog"]
    finally:
        with owned.connect() as conn:
            conn.execute("DROP TABLE IF EXISTS public.exact_probe")


def test_idle_connection_and_dict_row_factory(cluster):
    from psycopg.rows import dict_row

    owned, tool = cluster
    with owned.connect() as conn:
        conn.row_factory = dict_row
        first = tool.load_snapshot_helper().snapshot_catalog(conn)
        second = tool.load_snapshot_helper().snapshot_catalog(conn)
        assert first == second
        assert conn.execute("SELECT 1 AS kept").fetchone() == {"kept": 1}


def test_owner_and_acl_are_explicitly_excluded(catalog_db):
    conn, helper = catalog_db
    before = helper.snapshot_catalog(conn)
    conn.execute("CREATE ROLE catalog_test_owner")
    conn.execute("ALTER TABLE catalog_test.t OWNER TO catalog_test_owner")
    conn.execute("GRANT SELECT ON catalog_test.t TO PUBLIC")
    assert helper.snapshot_catalog(conn) == before


def test_active_read_committed_transaction_fails_closed(cluster):
    owned, tool = cluster
    with owned.connect() as conn:
        conn.execute("SELECT 1")
        with pytest.raises(RuntimeError, match="^catalog_requires_repeatable_read$"):
            tool.load_snapshot_helper().snapshot_catalog(conn)
        assert conn.execute("SELECT 2").fetchone() == (2,)


def _foreign_key_fixture(conn):
    conn.execute("CREATE TABLE catalog_test.parent (id integer PRIMARY KEY)")
    conn.execute(
        "CREATE TABLE catalog_test.child (id integer PRIMARY KEY,parent_id integer,"
        "CONSTRAINT parent_fk FOREIGN KEY(parent_id) REFERENCES catalog_test.parent(id) "
        "DEFERRABLE INITIALLY IMMEDIATE)"
    )
    conn.execute("INSERT INTO catalog_test.parent VALUES(17)")
    conn.execute("INSERT INTO catalog_test.child VALUES(17,17)")


@pytest.mark.parametrize("table", ["child", "parent"])
def test_disabled_internal_fk_triggers_change_catalog_and_allow_orphans(catalog_db, table):
    from psycopg import errors, sql

    conn, helper = catalog_db
    _foreign_key_fixture(conn)
    before = helper.snapshot_catalog(conn)
    assert before["objects"]["internal_triggers"]["count"] == 4
    # Checking both sides covers insertion checks and referenced-row actions.
    orphan = (
        "INSERT INTO catalog_test.child VALUES(18,999)"
        if table == "child"
        else "DELETE FROM catalog_test.parent WHERE id=17"
    )
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction(force_rollback=True):
        conn.execute(orphan)
    conn.execute(
        sql.SQL("ALTER TABLE {} DISABLE TRIGGER ALL").format(sql.Identifier("catalog_test", table))
    )
    after = helper.snapshot_catalog(conn)
    assert [
        key for key in before["objects"] if before["objects"][key] != after["objects"][key]
    ] == ["internal_triggers"]
    assert (
        conn.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgrelid=%s::regclass "
            "AND tgisinternal AND tgenabled='D'",
            ("catalog_test." + table,),
        ).fetchone()[0]
        == 2
    )
    with conn.transaction(force_rollback=True):
        conn.execute(orphan)
        assert (
            conn.execute(
                "SELECT count(*) FROM catalog_test.child c LEFT JOIN catalog_test.parent p "
                "ON p.id=c.parent_id WHERE p.id IS NULL"
            ).fetchone()[0]
            == 1
        )


@pytest.mark.parametrize(
    "mode,expected", [("DISABLE", "D"), ("ENABLE REPLICA", "R"), ("ENABLE ALWAYS", "A")]
)
def test_each_internal_trigger_enable_mode_is_fingerprinted(catalog_db, mode, expected):
    from psycopg import sql

    conn, helper = catalog_db
    _foreign_key_fixture(conn)
    before = helper.snapshot_catalog(conn)
    # The generated name is only used to address an actual trigger in this test;
    # it must not enter the catalog fingerprint.
    trigger = conn.execute(
        "SELECT tgname FROM pg_trigger WHERE tgrelid='catalog_test.child'::regclass "
        "AND tgisinternal ORDER BY tgtype LIMIT 1"
    ).fetchone()[0]
    conn.execute(
        sql.SQL("ALTER TABLE catalog_test.child {} TRIGGER {}").format(
            sql.SQL(mode), sql.Identifier(trigger)
        )
    )
    assert (
        conn.execute(
            "SELECT tgenabled FROM pg_trigger WHERE "
            "tgrelid='catalog_test.child'::regclass AND tgname=%s",
            (trigger,),
        ).fetchone()[0]
        == expected
    )
    after = helper.snapshot_catalog(conn)
    assert before["objects"]["constraints"] == after["objects"]["constraints"]
    assert before["objects"]["internal_triggers"] != after["objects"]["internal_triggers"]


@pytest.mark.parametrize("definition", ["DEFERRABLE INITIALLY DEFERRED", "NOT DEFERRABLE"])
def test_internal_fk_deferral_state_is_fingerprinted(catalog_db, definition):
    from psycopg import sql

    conn, helper = catalog_db
    _foreign_key_fixture(conn)
    before = helper.snapshot_catalog(conn)
    before_flags = conn.execute(
        "SELECT tgdeferrable,tginitdeferred FROM pg_trigger "
        "WHERE tgrelid='catalog_test.child'::regclass AND tgisinternal ORDER BY tgtype"
    ).fetchall()
    conn.execute(
        sql.SQL("ALTER TABLE catalog_test.child ALTER CONSTRAINT parent_fk {}").format(
            sql.SQL(definition)
        )
    )
    after_flags = conn.execute(
        "SELECT tgdeferrable,tginitdeferred FROM pg_trigger "
        "WHERE tgrelid='catalog_test.child'::regclass AND tgisinternal ORDER BY tgtype"
    ).fetchall()
    assert before_flags != after_flags
    assert (
        before["objects"]["internal_triggers"]
        != helper.snapshot_catalog(conn)["objects"]["internal_triggers"]
    )


def test_internal_generated_oid_names_are_not_identity(catalog_db):
    conn, helper = catalog_db
    _foreign_key_fixture(conn)
    before = helper.snapshot_catalog(conn)
    names_query = (
        "SELECT tgname FROM pg_trigger WHERE tgrelid IN "
        "('catalog_test.child'::regclass,'catalog_test.parent'::regclass) "
        "AND tgisinternal ORDER BY tgname"
    )
    old_names = conn.execute(names_query).fetchall()
    conn.execute("ALTER TABLE catalog_test.child DROP CONSTRAINT parent_fk")
    conn.execute(
        "ALTER TABLE catalog_test.child ADD CONSTRAINT parent_fk FOREIGN KEY(parent_id) "
        "REFERENCES catalog_test.parent(id) DEFERRABLE INITIALLY IMMEDIATE"
    )
    assert old_names != conn.execute(names_query).fetchall()
    assert before == helper.snapshot_catalog(conn)


def test_deferrable_unique_recheck_trigger_is_included(catalog_db):
    conn, helper = catalog_db
    conn.execute("ALTER TABLE catalog_test.t DROP CONSTRAINT pair_unique")
    conn.execute(
        "ALTER TABLE catalog_test.t ADD CONSTRAINT pair_unique "
        "UNIQUE(a,b) DEFERRABLE INITIALLY DEFERRED"
    )
    before = helper.snapshot_catalog(conn)
    assert before["objects"]["internal_triggers"]["count"] == 1
    conn.execute("ALTER TABLE catalog_test.t DISABLE TRIGGER ALL")
    assert (
        before["objects"]["internal_triggers"]
        != helper.snapshot_catalog(conn)["objects"]["internal_triggers"]
    )
