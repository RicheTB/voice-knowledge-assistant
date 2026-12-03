"""Synthetic tests for the read-only migration catalog projection."""

import json

import pytest
from vka_core import migration_catalog

_VALID_SETTINGS = (
    170017,
    "repeatable read",
    "on",
    "pg_catalog",
    "UTC",
    "ISO, YMD",
    "postgres",
    "off",
    "hex",
    "3",
    "off",
    "C",
    "on",
    "UTF8",
    "UTF8",
)


def _projection_width(query):
    """Count top-level SELECT expressions for a minimal cursor description fake."""
    depth = 0
    bracket_depth = 0
    quote = None
    escaped = False
    select_end = None
    index = 0
    commas = 0
    while index < len(query):
        char = query[index]
        if quote:
            if char == quote:
                if index + 1 < len(query) and query[index + 1] == quote:
                    index += 2
                    continue
                quote = None
            elif char == "\\" and quote == "'" and not escaped:
                escaped = True
                index += 1
                continue
            escaped = False
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "[":
            bracket_depth += 1
        elif char == "]":
            bracket_depth -= 1
        elif depth == 0 and bracket_depth == 0:
            if select_end is None and query[index : index + 6].upper() == "SELECT":
                select_end = index + 6
            elif select_end is not None and query[index : index + 4].upper() == "FROM":
                return commas + 1
            elif select_end is not None and char == ",":
                commas += 1
        index += 1
    raise AssertionError(f"could not count projection fields: {query}")


class FakeCursor:
    def __init__(self, connection, name=None):
        self.connection = connection
        self.name = name
        self.rows = []
        self.description = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement):
        self.connection.statements.append(statement)
        if "current_setting" in statement:
            self.rows = [self.connection.settings]
            return
        if " LIMIT 0" in statement:
            for name, query in migration_catalog._QUERIES.items():
                if query.rstrip() in statement:
                    width = _projection_width(query)
                    self.description = [None] * width
                    self.rows = []
                    return
        for name, query in migration_catalog._QUERIES.items():
            if query.rstrip() in statement:
                width = _projection_width(query)
                aliases = ",".join(f'q."c{index}"' for index in range(width))
                alias_list = ",".join(f'"c{index}"' for index in range(width))
                assert f"pg_catalog.jsonb_build_array({aliases})::text" in statement
                assert f"AS q ({alias_list})" in statement
                self.rows = []
                for row in self.connection.section_rows.get(name, []):
                    encoded = json.dumps(
                        list(row), ensure_ascii=False, separators=(",", ":"), allow_nan=False
                    )
                    size = len(encoded.encode("utf-8"))
                    self.rows.append(
                        (encoded if size <= migration_catalog._MAX_ROW_BYTES else None, size)
                    )
                self.connection.server_cursor_sizes.append(self.itersize)
                return
        raise AssertionError(f"unexpected query: {statement}")

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class FakeConnection:
    def __init__(
        self,
        section_rows=None,
        settings=_VALID_SETTINGS,
        autocommit=False,
    ):
        self.statements = []
        self.settings = settings
        self.section_rows = section_rows or {}
        self.autocommit = autocommit
        self.server_cursor_sizes = []

    def cursor(self, name=None):
        return FakeCursor(self, name)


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

    assert len(connection.statements) == 2 * len(migration_catalog._SECTIONS) + 1
    assert connection.server_cursor_sizes == [1] * len(migration_catalog._SECTIONS)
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

    columns_query = migration_catalog._QUERIES["columns"]
    assert migration_catalog._ATTRIBUTE_OPTIONS_EXPRESSION in columns_query
    assert "pg_catalog.unnest(a.attoptions) WITH ORDINALITY" in columns_query
    assert (
        "pg_catalog.split_part(attribute_option.value, '=', 1)"
        "\n                         <> 'pg_attver'"
        in columns_query
    )
    assert "NOT LIKE" not in columns_query
    assert "COALESCE((\n                   SELECT pg_catalog.array_agg(" not in columns_query
    assert "ARRAY[]::pg_catalog.text[]" not in columns_query
    assert "a.attfdwoptions" in columns_query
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
    assert "t.tgattr::pg_catalog.int2[]" in migration_catalog._QUERIES["internal_triggers"]
    assert "t.tgattr::pg_catalog.smallint[]" not in migration_catalog._QUERIES["internal_triggers"]


def test_attribute_options_projection_is_reusable_sql():
    expression = migration_catalog._ATTRIBUTE_OPTIONS_EXPRESSION

    assert expression.startswith("(") and expression.endswith(")")
    assert "pg_catalog.split_part(attribute_option.value, '=', 1)" in expression
    assert "<> 'pg_attver'" in expression


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        (
            (160009, *_VALID_SETTINGS[1:]),
            "migration_catalog_requires_pg17",
        ),
        (
            (170017, "read committed", *_VALID_SETTINGS[2:]),
            "migration_catalog_requires_read_only_repeatable_read",
        ),
        (
            (170017, "repeatable read", "off", *_VALID_SETTINGS[3:]),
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

    with pytest.raises(RuntimeError, match="migration_catalog_row_invalid"):
        migration_catalog.migration_catalog_objects(connection)


def test_catalog_rows_are_bounded_and_fetched_one_at_a_time():
    connection = FakeConnection(
        section_rows={"schemas": [(f"schema_{index}",) for index in range(10_001)]}
    )

    with pytest.raises(RuntimeError, match="migration_catalog_row_limit"):
        migration_catalog.migration_catalog_objects(connection)

    assert connection.server_cursor_sizes == [1]


def test_catalog_projection_has_a_total_encoded_size_limit():
    connection = FakeConnection(section_rows={"schemas": [("schema",)]})

    with pytest.raises(RuntimeError, match="migration_catalog_projection_limit"):
        migration_catalog._select_catalog_section(
            connection,
            "schemas",
            migration_catalog._QUERIES["schemas"],
            migration_catalog._MAX_PROJECTION_BYTES,
        )

    assert connection.server_cursor_sizes == [1]


def test_oversized_catalog_row_is_rejected_before_text_enters_client(monkeypatch):
    monkeypatch.setattr(migration_catalog, "_MAX_ROW_BYTES", 4)
    connection = FakeConnection(section_rows={"schemas": [("a value wider than four bytes",)]})

    with pytest.raises(RuntimeError, match="migration_catalog_row_limit"):
        migration_catalog.migration_catalog_objects(connection)

    query = connection.statements[2]
    assert "CASE WHEN pg_catalog.octet_length" in query
    assert connection.server_cursor_sizes == [1]


def test_catalog_composes_json_from_explicit_scalar_columns():
    connection = FakeConnection(section_rows={"types": [("public", "mood", "e")]})

    migration_catalog.migration_catalog_objects(connection)

    query = migration_catalog._QUERIES["types"].rstrip()
    statement = next(item for item in connection.statements if query in item and "AS q (" in item)
    assert "jsonb_build_array(q.*)" not in statement
    width = _projection_width(migration_catalog._QUERIES["types"])
    aliases = ",".join(f'"c{index}"' for index in range(width))
    assert f"AS q ({aliases})" in statement


def test_rejects_autocommit_and_noncanonical_session_state_before_catalog_reads():
    connection = FakeConnection(autocommit=True)

    with pytest.raises(RuntimeError, match="migration_catalog_requires_caller_transaction"):
        migration_catalog.migration_catalog_objects(connection)

    assert connection.statements == []

    bad_search_path = FakeConnection(
        settings=(*_VALID_SETTINGS[:3], "public", *_VALID_SETTINGS[4:])
    )
    with pytest.raises(RuntimeError, match="migration_catalog_requires_pg_catalog_search_path"):
        migration_catalog.migration_catalog_objects(bad_search_path)

    assert len(bad_search_path.statements) == 1
    assert "current_setting('search_path', true)" in bad_search_path.statements[0]

    invalid_gucs = (
        (None, *_VALID_SETTINGS[5:]),
        ("America/Los_Angeles", *_VALID_SETTINGS[5:]),
        ("UTC", None, *_VALID_SETTINGS[6:]),
        ("UTC", "ISO, MDY", *_VALID_SETTINGS[6:]),
        ("UTC", "ISO, YMD", None, *_VALID_SETTINGS[7:]),
        ("UTC", "ISO, YMD", "sql_standard", *_VALID_SETTINGS[7:]),
        ("UTC", "ISO, YMD", "postgres", "on", *_VALID_SETTINGS[8:]),
        ("UTC", "ISO, YMD", "postgres", "off", "escape", *_VALID_SETTINGS[9:]),
        ("UTC", "ISO, YMD", "postgres", "off", "hex", "0", *_VALID_SETTINGS[10:]),
        ("UTC", "ISO, YMD", "postgres", "off", "hex", "3", "on", *_VALID_SETTINGS[11:]),
        (
            "UTC",
            "ISO, YMD",
            "postgres",
            "off",
            "hex",
            "3",
            "off",
            "de_DE.UTF-8",
            *_VALID_SETTINGS[12:],
        ),
        (
            "UTC",
            "ISO, YMD",
            "postgres",
            "off",
            "hex",
            "3",
            "off",
            "C",
            "off",
            *_VALID_SETTINGS[13:],
        ),
        ("UTC", "ISO, YMD", "postgres", "off", "hex", "3", "off", "C", "on", "LATIN1", "LATIN1"),
        ("UTC", "ISO, YMD", "postgres", "off", "hex", "3", "off", "C", "on", "UTF8", "LATIN1"),
    )
    for gucs in invalid_gucs:
        bad_guc_connection = FakeConnection(settings=(*_VALID_SETTINGS[:4], *gucs))
        with pytest.raises(
            RuntimeError,
            match="migration_catalog_requires_canonical_session_gucs",
        ):
            migration_catalog.migration_catalog_objects(bad_guc_connection)

        assert len(bad_guc_connection.statements) == 1
        assert len(bad_guc_connection.statements) == 1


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


def test_check_expression_canonicalizes_only_associative_and_grouping():
    source = "(((a AND b) AND (c AND d)))"
    restored = "((a AND b AND c AND d))"

    assert migration_catalog.canonical_check_expression(source) == (
        migration_catalog.canonical_check_expression(restored)
    )
    assert migration_catalog.canonical_check_expression("a OR (b AND c)") != (
        migration_catalog.canonical_check_expression("(a OR b) AND c")
    )


def test_check_expression_keeps_and_inside_literals_between_and_case_opaque():
    expression = "label = 'bread AND butter' AND n BETWEEN 1 AND 4 AND " \
        "(CASE WHEN enabled THEN left_ok AND right_ok ELSE false END)"

    normalized = migration_catalog.canonical_check_expression(expression)

    assert normalized[0] == "AND"
    assert len(normalized) == 4
    assert "'bread AND butter'" in json.dumps(normalized)
    assert "BETWEEN 1 AND 4" in json.dumps(normalized)
    assert "left_ok AND right_ok" in json.dumps(normalized)


def test_check_expression_preserves_quoted_identifier_case_and_boolean_words():
    upper = '"a AND b" = 1 AND enabled'
    lower = '"a and b" = 1 AND enabled'

    assert migration_catalog.canonical_check_expression(upper) == ["RAW", upper]
    assert migration_catalog.canonical_check_expression(lower) == ["RAW", lower]
    assert migration_catalog.canonical_check_expression(upper) != (
        migration_catalog.canonical_check_expression(lower)
    )
