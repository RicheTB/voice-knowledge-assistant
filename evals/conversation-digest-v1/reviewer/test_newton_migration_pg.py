"""PG counterexample: a pre-lifecycle source survives migration with zero revisions."""
from pathlib import Path

import psycopg
from vka_core.chat_store import ChatRepository

ROOT = Path(__file__).resolve().parents[3]


def test_preexisting_source_has_zero_revisions_and_rejects_unbound_snapshot(pg_dsn):
    with psycopg.connect(pg_dsn) as conn:
        conn.execute('CREATE SCHEMA vka_vector')
        conn.execute((ROOT / 'packages/core/vka_core/vector_sql/001_vectors.sql').read_text())
        conn.execute("INSERT INTO vka_vector.sources(owner_id,scope_id,source_id) VALUES ('owner','topic','source')")
        conn.execute("INSERT INTO vka_vector.versions VALUES ('v1','owner','topic','source',%s,'synthetic')", ('a' * 64,))
        conn.execute("UPDATE vka_vector.sources SET current_version_id='v1' WHERE source_id='source'")
        conn.execute((ROOT / 'packages/core/vka_core/vector_sql/002_index_lifecycle.sql').read_text())
        scope = conn.execute('SELECT active_generation_id,index_revision,data_revision FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s', ('owner','topic')).fetchone()
        assert scope == (None, 0, 0)
        assert conn.execute("SELECT current_version_id FROM vka_vector.sources WHERE source_id='source'").fetchone() == ('v1',)
        source_free = conn.execute("SELECT 1 FROM vka_vector.sources WHERE owner_id=%s AND scope_id=%s LIMIT 1", ("owner", "topic")).fetchone() is None
        assert not ChatRepository._context_matches(dict(zip(('active_generation_id','index_revision','data_revision'), scope)), None, source_free=source_free)
