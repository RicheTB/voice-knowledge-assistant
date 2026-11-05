"""SQLite evaluation of production empty-topic predicate, with synthetic staged rows.

This probes the actual SQL predicate, not PostgreSQL locks or full service execution.
"""
import sqlite3
from vka_core.authorized_chat import AuthorizedChatRepository

class DB:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        for schema in ('vka_vector', 'vka_source', 'vka_queue'):
            self.db.execute(f"ATTACH DATABASE ':memory:' AS {schema}")
        self.db.execute('CREATE TABLE vka_vector.scopes(owner_id TEXT,scope_id TEXT,active_generation_id TEXT,data_revision INT,index_revision INT,privacy_purged BOOLEAN)')
        self.db.execute('CREATE TABLE vka_vector.sources(owner_id TEXT,scope_id TEXT)')
        self.db.execute('CREATE TABLE vka_source.items(owner_id TEXT,scope_id TEXT,extracted_text TEXT)')
        self.db.execute('CREATE TABLE vka_queue.import_jobs(owner_id TEXT,scope_id TEXT,payload TEXT)')
        self.db.execute("INSERT INTO vka_vector.scopes VALUES ('o','t',NULL,0,0,0)")
    def execute(self, statement, params):
        return self.db.execute(statement.replace('%s', '?'), params)

def test_staged_material_and_queued_import_are_misclassified_as_empty():
    conn = DB()
    assert AuthorizedChatRepository._empty_topic(conn, 'o', 't')
    conn.db.execute("INSERT INTO vka_source.items VALUES ('o','t','synthetic extracted content')")
    conn.db.execute("INSERT INTO vka_queue.import_jobs VALUES ('o','t','synthetic queued import')")
    assert AuthorizedChatRepository._empty_topic(conn, 'o', 't')
    conn.db.execute("INSERT INTO vka_vector.sources VALUES ('o','t')")
    assert not AuthorizedChatRepository._empty_topic(conn, 'o', 't')
