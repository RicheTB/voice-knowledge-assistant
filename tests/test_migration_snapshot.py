"""Tests for read-only data inventory and source/target comparison."""

import hashlib
import json

import pytest
from vka_core import migration_catalog, migration_snapshot

_SETTINGS = (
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

    def execute(self, statement, params=None):
        self.connection.statements.append(statement)
        if not isinstance(statement, str):
            rendered = statement.as_string()
            assert rendered.lstrip().upper().startswith("SELECT")
            assert ";" not in rendered
            if self.name is None:
                self.rows = [self.connection.next_sequence_state()]
            else:
                self.connection.server_cursor_sizes.append(self.itersize)
                assert "ROW(t.*)::text" in rendered
                assert "CASE WHEN pg_catalog.octet_length" in rendered
                self.rows = [self.connection.table_row]
        elif "current_setting" in statement:
            self.rows = [self.connection.settings]
        elif any(query.rstrip() in statement for query in migration_catalog._QUERIES.values()):
            section, _ = next(
                (name, query)
                for name, query in migration_catalog._QUERIES.items()
                if query.rstrip() in statement
            )
            rows = self.connection.catalog_rows.get(section, [])
            if " LIMIT 0" in statement:
                self.description = [None] * (len(rows[0]) if rows else 1)
                self.rows = []
            else:
                self.connection.server_cursor_sizes.append(self.itersize)
                self.rows = []
                for row in rows:
                    encoded = json.dumps(
                        list(row), ensure_ascii=False, separators=(",", ":"), allow_nan=False
                    )
                    size = len(encoded.encode("utf-8"))
                    self.rows.append(
                        (encoded if size <= migration_catalog._MAX_ROW_BYTES else None, size)
                    )
        elif "FROM pg_catalog.pg_namespace AS n" in statement:
            self.rows = [(schema,) for schema in migration_snapshot._PROJECT_SCHEMAS]
        elif "c.relkind IN ('r','p')" in statement:
            self.rows = self.connection.table_names
        elif "c.relkind='S'" in statement:
            self.rows = [("vka_queue", "job_id_seq")]
        else:
            raise AssertionError(f"unexpected query: {statement}")

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class FakeConnection:
    def __init__(
        self,
        settings=_SETTINGS,
        autocommit=False,
        sequence_states=None,
        catalog_rows=None,
        table_names=None,
        table_row=None,
    ):
        self.settings = settings
        self.autocommit = autocommit
        self.statements = []
        self.sequence_states = iter(sequence_states or [(51, True), (51, True)])
        self.catalog_rows = catalog_rows or {}
        self.table_names = table_names or [("vka_chat", "messages")]
        self.table_row = table_row or ("(1)", 3)
        self.server_cursor_sizes = []

    def next_sequence_state(self):
        return next(self.sequence_states)

    def cursor(self, name=None):
        return FakeCursor(self, name)


def _catalog(sections=None):
    sections = sections or {}
    return {
        "format": 1,
        "postgres_major": 17,
        "owner_acl_included": False,
        "sections": {name: sections.get(name, []) for name in migration_catalog._SECTIONS},
    }


def _snapshot(*, tables=None, sequences=None, sections=None):
    return {
        "format": 1,
        "inventory": {
            "format": 1,
            "schemas": list(migration_snapshot._PROJECT_SCHEMAS),
            "tables": tables or [],
            "sequences": sequences or [],
        },
        "catalog": _catalog(sections),
    }


def test_data_inventory_hashes_rows_and_records_sequence_state_read_only():
    connection = FakeConnection()

    result = migration_snapshot.migration_data_inventory(connection)

    row = b"(1)"
    expected = hashlib.sha256(len(row).to_bytes(8, "big") + row).hexdigest()
    assert result == {
        "format": 1,
        "schemas": list(migration_snapshot._PROJECT_SCHEMAS),
        "tables": [{"schema": "vka_chat", "name": "messages", "rows": 1, "sha256": expected}],
        "sequences": [
            {"schema": "vka_queue", "name": "job_id_seq", "last_value": 51, "is_called": True}
        ],
    }
    assert all(
        statement.lstrip().upper().startswith("SELECT")
        for statement in connection.statements
        if isinstance(statement, str)
    )
    assert all(
        ";" not in statement for statement in connection.statements if isinstance(statement, str)
    )
    assert all(
        "LIMIT 10001" in statement
        for statement in connection.statements
        if isinstance(statement, str) and "c.relkind" in statement
    )
    assert connection.server_cursor_sizes == [1]


def test_data_inventory_rejects_bad_session_before_project_reads():
    connection = FakeConnection(settings=(*_SETTINGS[:1], "read committed", *_SETTINGS[2:]))

    with pytest.raises(RuntimeError, match="migration_catalog_requires_read_only_repeatable_read"):
        migration_snapshot.migration_data_inventory(connection)

    assert len(connection.statements) == 1


def test_data_inventory_rejects_autocommit_before_any_query():
    connection = FakeConnection(autocommit=True)

    with pytest.raises(RuntimeError, match="migration_catalog_requires_caller_transaction"):
        migration_snapshot.migration_data_inventory(connection)

    assert connection.statements == []


def test_data_inventory_caps_discovered_objects_before_scanning_rows():
    connection = FakeConnection(table_names=[("vka_chat", f"table_{n}") for n in range(10_001)])

    with pytest.raises(RuntimeError, match="migration_snapshot_object_limit"):
        migration_snapshot.migration_data_inventory(connection)

    assert not any(not isinstance(statement, str) for statement in connection.statements)


def test_data_inventory_rejects_oversized_row_before_receiving_row_text():
    connection = FakeConnection(table_row=(None, migration_snapshot._MAX_ROW_BYTES + 1))

    with pytest.raises(RuntimeError, match="migration_snapshot_row_limit"):
        migration_snapshot.migration_data_inventory(connection)


def test_data_inventory_rejects_sequence_change_during_table_scan():
    connection = FakeConnection(sequence_states=[(51, True), (52, True)])

    with pytest.raises(RuntimeError, match="migration_snapshot_sequence_changed"):
        migration_snapshot.migration_data_inventory(connection)


def test_data_inventory_rejects_sequence_state_outside_postgres_bigint():
    connection = FakeConnection(sequence_states=[(2**63, True)])

    with pytest.raises(RuntimeError, match="migration_snapshot_sequence_invalid"):
        migration_snapshot.migration_data_inventory(connection)


def test_comparison_accepts_identical_snapshot_and_returns_private_digests():
    snapshot = _snapshot(
        tables=[{"schema": "vka_chat", "name": "messages", "rows": 4, "sha256": "a" * 64}],
        sequences=[
            {"schema": "vka_queue", "name": "job_id_seq", "last_value": 8, "is_called": True}
        ],
        sections={"schemas": [["public"], ["vka_chat"]]},
    )

    result = migration_snapshot.compare_migration_snapshots(snapshot, snapshot)

    assert result["status"] == "exact_match"
    assert result["difference_count"] == 0
    assert result["differences"] == []
    assert result["source_sha256"] == result["target_sha256"]


def test_comparison_accepts_json_round_trip_with_sorted_object_keys():
    snapshot = _snapshot(sections={"schemas": [["public"]], "relations": [["x"]]})
    restored = json.loads(json.dumps(snapshot, sort_keys=True))

    result = migration_snapshot.compare_migration_snapshots(restored, restored)

    assert result["status"] == "exact_match"


def test_comparison_accepts_pg_dump_flattened_check_and_grouping():
    source = _snapshot(
        sections={
            "constraints": [[
                "vka_chat", "stream", "stream_bound", "c", True, False, False,
                True, True, 0, None, None, None, None, None,
                "CHECK (((stream_seq >= 0) AND (stream_seq <= 512)) AND "
                "((batch_seq >= 0) AND (batch_seq <= stream_seq)))",
                "(((stream_seq >= 0) AND (stream_seq <= 512)) AND "
                "((batch_seq >= 0) AND (batch_seq <= stream_seq)))",
            ]]
        }
    )
    target = _snapshot(
        sections={
            "constraints": [[
                "vka_chat", "stream", "stream_bound", "c", True, False, False,
                True, True, 0, None, None, None, None, None,
                "CHECK ((stream_seq >= 0) AND (stream_seq <= 512) AND "
                "(batch_seq >= 0) AND (batch_seq <= stream_seq))",
                "((stream_seq >= 0) AND (stream_seq <= 512) AND "
                "(batch_seq >= 0) AND (batch_seq <= stream_seq))",
            ]]
        }
    )

    result = migration_snapshot.compare_migration_snapshots(source, target)

    assert result["status"] == "exact_match"
    assert result["difference_count"] == 0


def test_comparison_still_distinguishes_check_or_grouping():
    source = _snapshot(
        sections={"constraints": [[
            "vka_chat", "stream", "stream_guard", "c", True, False, False,
            True, True, 0, None, None, None, None, None,
            "CHECK ((a OR b) AND c)", "(a OR b) AND c",
        ]]}
    )
    target = _snapshot(
        sections={"constraints": [[
            "vka_chat", "stream", "stream_guard", "c", True, False, False,
            True, True, 0, None, None, None, None, None,
            "CHECK (a OR (b AND c))", "a OR (b AND c)",
        ]]}
    )

    result = migration_snapshot.compare_migration_snapshots(source, target)

    assert result["status"] == "mismatch"
    assert result["differences"][0]["section"] == "constraints"


def test_comparison_distinguishes_boolean_from_integer_catalog_values():
    source = _snapshot(sections={"relations": [[False]]})
    target = _snapshot(sections={"relations": [[0]]})

    result = migration_snapshot.compare_migration_snapshots(source, target)

    assert result["status"] == "mismatch"
    assert result["difference_count"] == 1
    assert result["differences"][0]["section"] == "relations"


def test_comparison_rejects_catalog_projection_over_byte_limit(monkeypatch):
    monkeypatch.setattr(migration_snapshot, "_MAX_CATALOG_BYTES", 10)
    snapshot = _snapshot(sections={"schemas": [["x" * 20]]})

    with pytest.raises(ValueError, match="migration_snapshot_invalid"):
        migration_snapshot.compare_migration_snapshots(snapshot, _snapshot())


def test_comparison_rejects_overdeep_catalog_values():
    nested = "leaf"
    for _ in range(migration_snapshot._MAX_CATALOG_DEPTH):
        nested = [nested]
    snapshot = _snapshot(sections={"schemas": [[nested]]})

    with pytest.raises(ValueError, match="migration_snapshot_invalid"):
        migration_snapshot.compare_migration_snapshots(snapshot, _snapshot())


def test_comparison_reports_table_sequence_and_catalog_differences_without_rows():
    source = _snapshot(
        tables=[{"schema": "vka_chat", "name": "messages", "rows": 4, "sha256": "a" * 64}],
        sequences=[
            {"schema": "vka_queue", "name": "job_id_seq", "last_value": 8, "is_called": True}
        ],
        sections={"schemas": [["public"]]},
    )
    target = _snapshot(
        tables=[{"schema": "vka_chat", "name": "messages", "rows": 5, "sha256": "b" * 64}],
        sequences=[
            {"schema": "vka_queue", "name": "job_id_seq", "last_value": 9, "is_called": True}
        ],
        sections={"schemas": [["public"], ["vka_chat"]]},
    )

    result = migration_snapshot.compare_migration_snapshots(source, target)

    assert result["status"] == "mismatch"
    assert result["difference_count"] == 3
    assert [item["kind"] for item in result["differences"]] == ["table", "sequence", "catalog"]
    assert result["differences"][0]["source_rows"] == 4
    assert result["differences"][0]["target_rows"] == 5
    assert "row" not in result["differences"][0]
    assert result["differences"][-1]["section"] == "schemas"


def test_comparison_bounds_difference_details():
    source = _snapshot(sections={"schemas": [["one"]], "relations": [["before"]]})
    target = _snapshot(sections={"schemas": [["two"]], "relations": [["after"]]})

    result = migration_snapshot.compare_migration_snapshots(source, target, max_differences=1)

    assert result["difference_count"] == 2
    assert len(result["differences"]) == 1
    assert result["differences_truncated"] is True


@pytest.mark.parametrize(
    "snapshot",
    [
        {},
        {"format": 2, "inventory": {}, "catalog": {}},
        _snapshot(
            tables=[{"schema": "vka_chat", "name": "messages", "rows": True, "sha256": "a" * 64}]
        ),
        _snapshot(
            sequences=[
                {
                    "schema": "vka_queue",
                    "name": "job_id_seq",
                    "last_value": 2**63,
                    "is_called": True,
                }
            ]
        ),
        _snapshot(sections={"schemas": [[1.25]]}),
    ],
)
def test_comparison_rejects_malformed_snapshots(snapshot):
    with pytest.raises(ValueError, match="migration_snapshot_invalid"):
        migration_snapshot.compare_migration_snapshots(snapshot, _snapshot())


def test_comparison_rejects_invalid_detail_bound():
    with pytest.raises(ValueError, match="migration_snapshot_invalid"):
        migration_snapshot.compare_migration_snapshots(_snapshot(), _snapshot(), max_differences=0)


def test_migration_snapshot_captures_catalog_with_same_transaction_connection():
    connection = FakeConnection()

    result = migration_snapshot.migration_snapshot(connection)

    assert set(result) == {"format", "inventory", "catalog"}
    assert result["catalog"]["postgres_major"] == 17
    assert len(connection.server_cursor_sizes) == len(migration_catalog._SECTIONS) + 1
