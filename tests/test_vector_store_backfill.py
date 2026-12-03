from psycopg.rows import dict_row
from vka_core.vector_store import VectorRepository


class _Cursor:
    def __init__(self, connection, name, rows=(), row_factory=None):
        self.connection = connection
        self.name = name
        self.rows = rows
        self.row_factory = row_factory
        self.itersize = None

    def __enter__(self):
        self.connection.open_cursors.append(self)
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement, params=None):
        self.connection.statements.append((statement, params))

    def executemany(self, statement, values):
        batch = list(values)
        self.connection.batches.append(batch)
        self.connection.statements.append((statement, None))

    def __iter__(self):
        return iter(self.rows)


class _Connection:
    def __init__(self, rows):
        self.rows = rows
        self.open_cursors = []
        self.statements = []
        self.batches = []

    def cursor(self, name=None, row_factory=None):
        return _Cursor(self, name, self.rows if name else (), row_factory)

    def execute(self, statement, params=None):
        self.statements.append((statement, params))


def test_relation_backfill_streams_chunks_and_writes_at_most_500_facts_per_batch():
    declaration = "【关系：甲｜位于｜乙】"
    rows = [
        {
            "chunk_id": f"{index + 1:064x}",
            "source_id": "source",
            "version_sha256": "a" * 64,
            "start": index * 200,
            "text": declaration,
        }
        for index in range(501)
    ]
    connection = _Connection(rows)

    VectorRepository._materialize_relation_facts(
        connection, "owner", "scope", "00000000-0000-0000-0000-000000000001", "g_1"
    )

    source_cursor = connection.open_cursors[0]
    assert source_cursor.name == "relation_backfill_chunks"
    assert source_cursor.row_factory is dict_row
    assert source_cursor.itersize == 500
    assert [len(batch) for batch in connection.batches] == [500, 1]
    assert sum(map(len, connection.batches)) == 501
    assert all(
        batch_row[0:3] == ("owner", "scope", "00000000-0000-0000-0000-000000000001")
        for batch in connection.batches
        for batch_row in batch
    )
    assert 'ORDER BY s.source_id COLLATE "C",c.start_offset,e.chunk_id' in str(
        connection.statements[0][0]
    )
    assert connection.statements[-1][0].startswith(
        "UPDATE vka_vector.generations SET relations_ready=true"
    )
