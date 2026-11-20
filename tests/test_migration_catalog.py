"""Synthetic tests for the read-only migration catalog projection."""

import json

import pytest
from vka_core import migration_catalog


class FakeCursor:
    def __init__(self, responses, statements):
        self._responses = iter(responses)
        self._current = None
        self.statements = statements

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement):
        self.statements.append(statement)
        self._current = next(self._responses)

    def fetchall(self):
        return self._current


class FakeConnection:
    def __init__(
        self,
        section_rows=None,
        settings=(170017, "repeatable read", "on", "pg_catalog", "UTC", "ISO, YMD", "postgres"),
        autocommit=False,
    ):
        self.statements = []
        self.settings = settings
        self.section_rows = section_rows or {}
        self.autocommit = autocommit

    def cursor(self):
        responses = [
            [self.settings],
            *(self.section_rows.get(name, []) for name in migration_catalog._SECTIONS),
        ]
        return FakeCursor(responses, self.statements)


def test_returns_fixed_sections_and_byte_sorted_json_array_rows():
    connection = FakeConnection(
        section_rows={
            "schemas": [("zeta",), ("alpha",), ("é",)],
            "type_labels": [
                ("public", "mood", "冷静", "2"),
                ("public", "mood", "活跃", "1"),
            ],
            "types": [("public", "mood", "e", "E", True, None, ["pg_catalog", "text"])],
        }
    )

    result = migration_catalog.migration_catalog_objects(connection)

    assert list(result) == ["format", "postgres_major", "owner_acl_included", "sections"]
    assert result["format"] == 1
    assert result["postgres_major"] == 17
    assert result["owner_acl_included"] is False
    assert list(result["sections"]) == list(migration_catalog._SECTIONS)
    assert result["sections"]["schemas"] == [["alpha"], ["zeta"], ["é"]]
    assert result["sections"]["types"] == [
        ["public", "mood", "e", "E", True, None, ["pg_catalog", "text"]]
    ]
    assert result["sections"]["type_labels"] == [
        ["public", "mood", "冷静", "2"],
        ["public", "mood", "活跃", "1"],
    ]

    assert len(connection.statements) == len(migration_catalog._SECTIONS) + 1
    assert all(
        statement.lstrip().upper().startswith("SELECT") for statement in connection.statements
    )
    assert all(";" not in statement for statement in connection.statements)
    assert all("pg_catalog" in statement for statement in connection.statements)
    assert "current_setting('timezone', true)" in connection.statements[0]
    assert "current_setting('datestyle', true)" in connection.statements[0]
    assert "current_setting('intervalstyle', true)" in connection.statements[0]


def test_query_contract_is_select_only_and_contains_no_temp_ddl_or_snapshot_import():
    queries = [*migration_catalog._QUERIES.values()]
    assert tuple(migration_catalog._QUERIES) == migration_catalog._SECTIONS
    assert all(query.lstrip().upper().startswith("SELECT") for query in queries)
    assert all(";" not in query for query in queries)
    assert all("pg_catalog" in query for query in queries)
    assert all("CREATE TEMP" not in query.upper() for query in queries)
    assert all("pg_snapshot" not in query for query in queries)

    functions_query = migration_catalog._QUERIES["functions"]
    assert "p.prosupport::regproc::text" in functions_query
    assert "p.procost::text,p.prorows::text" in functions_query

    aggregates_query = migration_catalog._QUERIES["aggregates"]
    legacy_aggregate_references = (
        "a.aggtransfn::regproc::text",
        "a.aggfinalfn::regproc::text",
        "a.aggcombinefn::regproc::text",
        "a.aggserialfn::regproc::text",
        "a.aggdeserialfn::regproc::text",
        "a.aggmtransfn::regproc::text",
        "a.aggminvtransfn::regproc::text",
        "a.aggmfinalfn::regproc::text",
        "a.aggsortop::regoperator::text",
        "a.aggtranstype::regtype::text",
        "a.aggmtranstype::regtype::text",
    )
    positions = [aggregates_query.index(expression) for expression in legacy_aggregate_references]
    assert positions == sorted(positions)

    sequences_query = migration_catalog._QUERIES["sequences"]
    assert "s.seqtypid::regtype::text" in sequences_query

    extensions_query = migration_catalog._QUERIES["extensions"]
    assert "ARRAY(" in extensions_query
    assert "format('%I.%I',cn.nspname,c.relname)" in extensions_query
    assert "ORDER BY x.pos" in extensions_query

    types_query = migration_catalog._QUERIES["types"]
    for field in (
        "t.typtype",
        "t.typcategory",
        "t.typisdefined",
        "t.typtypmod",
        "t.typnotnull",
        "t.typlen",
        "t.typbyval",
        "t.typalign",
        "t.typstorage",
    ):
        assert field in types_query
    assert "pg_catalog.jsonb_build_array" in types_query
    assert "fn_ns.nspname, fn.proname, fn.prokind" in types_query
    assert "arg_ns.nspname, arg_type.typname" in types_query
    assert "pg_catalog.jsonb_agg" in types_query
    assert "ORDER BY arg.ordinality" in types_query
    assert (
        "pg_catalog.pg_get_expr(c.relpartbound,c.oid,false)"
        in migration_catalog._QUERIES["relations"]
    )
    assert (
        "pg_catalog.pg_get_constraintdef(k.oid,false)" in migration_catalog._QUERIES["constraints"]
    )
    assert (
        "pg_catalog.pg_get_expr(k.conbin,k.conrelid,false)"
        in migration_catalog._QUERIES["constraints"]
    )
    assert "enumsortorder::pg_catalog.text" in migration_catalog._QUERIES["type_labels"]


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        (
            (160009, "repeatable read", "on", "pg_catalog", "UTC", "ISO, YMD", "postgres"),
            "migration_catalog_requires_pg17",
        ),
        (
            (170017, "read committed", "on", "pg_catalog", "UTC", "ISO, YMD", "postgres"),
            "migration_catalog_requires_read_only_repeatable_read",
        ),
        (
            (170017, "repeatable read", "off", "pg_catalog", "UTC", "ISO, YMD", "postgres"),
            "migration_catalog_requires_read_only_repeatable_read",
        ),
    ],
)
def test_rejects_unsupported_server_or_transaction_before_catalog_reads(settings, error):
    connection = FakeConnection(settings=settings)

    with pytest.raises(RuntimeError, match=error):
        migration_catalog.migration_catalog_objects(connection)

    assert len(connection.statements) == 1
    assert connection.statements[0].lstrip().upper().startswith("SELECT")


def test_rejects_float_values_instead_of_emitting_noncanonical_json_numbers():
    connection = FakeConnection(section_rows={"schemas": [("public",)], "relations": [(1.5,)]})

    with pytest.raises(TypeError, match="unsupported_catalog_json_value:float"):
        migration_catalog.migration_catalog_objects(connection)


def test_rejects_autocommit_and_noncanonical_session_state_before_catalog_reads():
    connection = FakeConnection(autocommit=True)

    with pytest.raises(RuntimeError, match="migration_catalog_requires_caller_transaction"):
        migration_catalog.migration_catalog_objects(connection)

    assert connection.statements == []

    bad_search_path = FakeConnection(
        settings=(170017, "repeatable read", "on", "public", "UTC", "ISO, YMD", "postgres")
    )
    with pytest.raises(RuntimeError, match="migration_catalog_requires_pg_catalog_search_path"):
        migration_catalog.migration_catalog_objects(bad_search_path)

    assert len(bad_search_path.statements) == 1
    assert "current_setting('search_path', true)" in bad_search_path.statements[0]

    valid_settings = (170017, "repeatable read", "on", "pg_catalog", "UTC", "ISO, YMD", "postgres")
    invalid_gucs = (
        (None, "ISO, YMD", "postgres"),
        ("America/Los_Angeles", "ISO, YMD", "postgres"),
        ("UTC", None, "postgres"),
        ("UTC", "ISO, MDY", "postgres"),
        ("UTC", "ISO, YMD", None),
        ("UTC", "ISO, YMD", "sql_standard"),
    )
    for gucs in invalid_gucs:
        bad_guc_connection = FakeConnection(settings=(*valid_settings[:4], *gucs))
        with pytest.raises(
            RuntimeError,
            match="migration_catalog_requires_canonical_session_gucs",
        ):
            migration_catalog.migration_catalog_objects(bad_guc_connection)

        assert len(bad_guc_connection.statements) == 1
        assert all(
            query not in bad_guc_connection.statements
            for query in migration_catalog._QUERIES.values()
        )


def test_rows_are_compact_utf8_json_serializable_arrays():
    connection = FakeConnection(section_rows={"schemas": [("知识",), (None,)]})

    result = migration_catalog.migration_catalog_objects(connection)
    serialized = json.dumps(
        result,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )

    assert "\\u77" not in serialized
    assert "[null]" in serialized
    assert serialized.encode("utf-8")
