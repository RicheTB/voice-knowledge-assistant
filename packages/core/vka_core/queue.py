"""Transactional PostgreSQL queue; noop callers cannot operate import tasks."""

from contextlib import contextmanager
from hashlib import sha256
from importlib.resources import files
from uuid import UUID, uuid4

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row


class QueueError(RuntimeError):
    """A database operation failed; connection details are deliberately omitted."""


def _integer(value, name, minimum=1, maximum=2_147_483_647):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"invalid {name}")


def _kind(value):
    if value not in ("noop", "txt_import", "source_collect"):
        raise ValueError("invalid task kind")
    return value


class QueueRepository:
    def __init__(self, dsn: str):
        # Never fall back to libpq's ambient host/database/user when configuration is incomplete.
        if not isinstance(dsn, str) or not dsn.strip():
            raise ValueError("explicit database connection required")
        try:
            info = conninfo_to_dict(dsn)
        except psycopg.Error:
            raise QueueError("invalid database connection configuration") from None
        if any(not info.get(key, "").strip() for key in ("host", "dbname", "user")):
            raise ValueError("explicit database host, dbname and user required")
        if any(not host.strip() for host in info["host"].split(",")):
            raise ValueError("empty database host list item is not allowed")
        self._dsn = dsn

    @contextmanager
    def _transaction(self):
        try:
            with psycopg.connect(
                self._dsn,
                row_factory=dict_row,
                connect_timeout=3,
                options="-c statement_timeout=5000 -c lock_timeout=2000",
            ) as conn:
                yield conn
        except psycopg.Error:
            raise QueueError("queue database operation failed") from None

    def migrate(self) -> None:
        resources = sorted(
            (p for p in files("vka_core").joinpath("sql").iterdir() if p.name.endswith(".sql")),
            key=lambda p: p.name,
        )
        with self._transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(846271930128)")
            exists = conn.execute("SELECT to_regnamespace('vka_queue') AS schema").fetchone()[
                "schema"
            ]
            if exists is None:
                conn.execute("CREATE SCHEMA vka_queue")
                conn.execute(
                    "CREATE TABLE vka_queue.migrations "
                    "(version text PRIMARY KEY, checksum text NOT NULL)"
                )
            # An existing unrelated schema must fail rather than be adopted silently.
            applied = {
                r["version"]: r["checksum"]
                for r in conn.execute("SELECT version, checksum FROM vka_queue.migrations")
            }
            known = {p.name for p in resources}
            if applied.keys() - known:
                raise QueueError("unknown queue migration version")
            for resource in resources:
                sql = resource.read_text(encoding="utf-8")
                checksum = sha256(sql.encode()).hexdigest()
                if resource.name in applied:
                    if applied[resource.name] != checksum:
                        raise QueueError("queue migration checksum mismatch")
                    continue
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO vka_queue.migrations VALUES (%s, %s)", (resource.name, checksum)
                )

    @staticmethod
    def _event(conn, task):
        conn.execute(
            "INSERT INTO vka_queue.events(event_id, task_id, state, attempts) VALUES (%s,%s,%s,%s)",
            (uuid4(), task["id"], task["state"], task["attempts"]),
        )

    def enqueue(self, key: str, max_attempts: int = 3, deadline_seconds: int = 300) -> dict:
        if (
            not isinstance(key, str)
            or not 1 <= len(key) <= 128
            or key.startswith(("txt:", "source:"))
        ):
            raise ValueError("invalid key")
        _integer(max_attempts, "max_attempts", maximum=10)
        _integer(deadline_seconds, "deadline_seconds", maximum=86400)
        with self._transaction() as conn:
            task = conn.execute(
                "INSERT INTO vka_queue.tasks"
                "(id,key,state,max_attempts,deadline_seconds,deadline_at) "
                "VALUES (%s,%s,'queued',%s,%s,clock_timestamp()+%s*interval '1 second') "
                "ON CONFLICT (key) DO NOTHING RETURNING *",
                (uuid4(), key, max_attempts, deadline_seconds, deadline_seconds),
            ).fetchone()
            if task:
                self._event(conn, task)
            else:
                task = conn.execute("SELECT * FROM vka_queue.tasks WHERE key=%s", (key,)).fetchone()
                if task["kind"] != "noop" or (task["max_attempts"], task["deadline_seconds"]) != (
                    max_attempts,
                    deadline_seconds,
                ):
                    raise ValueError("idempotency parameters differ")
            return task

    def get(self, task_id: UUID, *, kind="noop") -> dict | None:
        with self._transaction() as conn:
            return conn.execute(
                "SELECT * FROM vka_queue.tasks WHERE id=%s AND kind=%s", (task_id, _kind(kind))
            ).fetchone()

    def events(self, task_id: UUID, *, kind="noop") -> list[dict]:
        with self._transaction() as conn:
            return conn.execute(
                "SELECT e.* FROM vka_queue.events e JOIN vka_queue.tasks t ON t.id=e.task_id "
                "WHERE task_id=%s AND t.kind=%s ORDER BY e.created_at,e.event_id",
                (task_id, _kind(kind)),
            ).fetchall()

    def claim(self, worker_id: str, lease_seconds: int = 30, *, kind="noop") -> dict | None:
        if not isinstance(worker_id, str) or not 1 <= len(worker_id) <= 128:
            raise ValueError("invalid worker_id")
        _integer(lease_seconds, "lease_seconds", maximum=300)
        with self._transaction() as conn:
            task = conn.execute(
                "WITH candidate AS (SELECT id FROM vka_queue.tasks "
                "WHERE state='queued' AND kind=%s "
                "AND available_at<=clock_timestamp() AND deadline_at>clock_timestamp() "
                "AND attempts<max_attempts ORDER BY available_at,created_at,id "
                "FOR UPDATE SKIP LOCKED LIMIT 1) "
                "UPDATE vka_queue.tasks t SET state='running', attempts=attempts+1, "
                "lease_token=%s,lease_expires_at=clock_timestamp()+%s*interval '1 second', "
                "worker_id=%s,updated_at=clock_timestamp() FROM candidate c "
                "WHERE t.id=c.id RETURNING t.*",
                (_kind(kind), uuid4(), lease_seconds, worker_id),
            ).fetchone()
            if task:
                self._event(conn, task)
            return task

    def _leased(self, task_id, token, lease_seconds=None, *, kind="noop"):
        with self._transaction() as conn:
            task = conn.execute(
                "SELECT * FROM vka_queue.tasks WHERE id=%s AND kind=%s FOR UPDATE",
                (task_id, _kind(kind)),
            ).fetchone()
            if not task:
                return False
            if lease_seconds is None:
                update = "state='succeeded',lease_token=NULL,lease_expires_at=NULL,worker_id=NULL"
                params = (task_id, token)
            else:
                update = "lease_expires_at=clock_timestamp()+%s*interval '1 second'"
                params = (lease_seconds, task_id, token)
            task = conn.execute(
                f"UPDATE vka_queue.tasks SET {update},updated_at=clock_timestamp() "
                "WHERE id=%s AND lease_token=%s AND state='running' "
                "AND lease_expires_at>clock_timestamp() AND deadline_at>clock_timestamp() "
                "RETURNING *",
                params,
            ).fetchone()
            if task:
                self._event(conn, task)
            return task is not None

    def complete(self, task_id, token) -> bool:
        return self._leased(task_id, token)

    def renew(self, task_id, token, lease_seconds=30, *, kind="noop") -> bool:
        _integer(lease_seconds, "lease_seconds", maximum=300)
        return self._leased(task_id, token, lease_seconds, kind=kind)

    def cancel(self, task_id, *, kind="noop") -> bool:
        with self._transaction() as conn:
            task = conn.execute(
                "SELECT * FROM vka_queue.tasks WHERE id=%s AND kind=%s FOR UPDATE",
                (task_id, _kind(kind)),
            ).fetchone()
            if not task:
                return False
            if task["state"] == "cancelled":
                return True
            if task["state"] not in ("queued", "running"):
                return False
            task = conn.execute(
                "UPDATE vka_queue.tasks SET state='cancelled',lease_token=NULL,"
                "lease_expires_at=NULL,worker_id=NULL,updated_at=clock_timestamp() "
                "WHERE id=%s RETURNING *",
                (task_id,),
            ).fetchone()
            self._event(conn, task)
            return True

    def recover_expired(self, limit=100, retry_delay_seconds=1, *, kind="noop") -> int:
        _integer(limit, "limit")
        if limit > 100:
            raise ValueError("limit exceeds recovery bound")
        _integer(retry_delay_seconds, "retry_delay_seconds", minimum=0, maximum=60)
        with self._transaction() as conn:
            tasks = conn.execute(
                "SELECT * FROM vka_queue.tasks WHERE kind=%s AND ((state='running' AND "
                "(lease_expires_at<=clock_timestamp() OR deadline_at<=clock_timestamp())) "
                "OR (state='queued' AND "
                "(deadline_at<=clock_timestamp() OR attempts>=max_attempts))) "
                "ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT %s",
                (_kind(kind), limit),
            ).fetchall()
            for task in tasks:
                updated = conn.execute(
                    "UPDATE vka_queue.tasks SET state=CASE WHEN deadline_at<=clock_timestamp() "
                    "OR attempts>=max_attempts THEN 'failed' ELSE 'queued' END,"
                    "lease_token=NULL,lease_expires_at=NULL,worker_id=NULL,"
                    "available_at=clock_timestamp()+%s*interval '1 second',"
                    "updated_at=clock_timestamp() WHERE id=%s RETURNING *",
                    (retry_delay_seconds, task["id"]),
                ).fetchone()
                self._event(conn, updated)
            return len(tasks)
