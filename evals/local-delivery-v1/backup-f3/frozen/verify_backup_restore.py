"""DEV015: synthetic, owned PG17 dump/restore; never accepts an external DSN.

Run with .venv/bin/python scripts/verify_backup_restore.py --report /new/absolute.json.
Optional --model-root and --assets together enable a separate real, offline BGE
rebuild. No API, collection worker, model worker, Redis or supplier is started.
Only supervised local parsing/encoding subprocesses are used. Reports are new,
0600 files; existing reports (including failures) are never overwritten.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path("/private/tmp/vka-dev015-backup")
PG_BIN = Path("/opt/homebrew/opt/postgresql@17/bin")
BASELINE = "d4df252329a655754ffc992808065e15d47cdef0"
OWNER, TOPIC = "backup-owner", "backup-topic"
DB_NAME = "vka_backup"
MARKER = "DEV015_OWNED_CLUSTER"
TOOLS = ("initdb", "pg_ctl", "postgres", "pg_dump", "pg_restore")
SNAPSHOT_HELPER = Path(__file__).with_name("pg_snapshot.py")
_catalog_helper = None


class VerificationError(RuntimeError):
    """Only static codes are rendered, never exception inputs or connection strings."""


def require(condition, code):
    if not condition:
        raise VerificationError(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest_file(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            h.update(block)
    return h.hexdigest()


def load_snapshot_helper():
    """Bind the sibling helper and its hash without relying on sys.path (-I)."""
    global _catalog_helper
    if _catalog_helper is None:
        digest = digest_file(SNAPSHOT_HELPER)
        spec = importlib.util.spec_from_file_location("dev015_pg_snapshot", SNAPSHOT_HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        require(digest_file(SNAPSHOT_HELPER) == digest, "snapshot_helper_changed_during_load")
        module.source_sha256 = digest
        _catalog_helper = module
    return _catalog_helper


def clean_environment(source):
    # PG* covers service files, options, SSL keys, GSS and passfiles. libpq can
    # also load TLS/GSS libraries/config from non-PG variables. Strip those too.
    exact = {
        "PYTHONPATH",
        "PYTHONHOME",
        "OPENSSL_CONF",
        "OPENSSL_MODULES",
        "SSLKEYLOGFILE",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "KRB5_CONFIG",
        "KRB5_KTNAME",
        "KRB5CCNAME",
        "KRB5_CLIENT_KTNAME",
        "PSQLRC",
        "GSS_USE_PROXY",
        "GSSPROXY_SOCKET",
    }
    return {
        k: v
        for k, v in source.items()
        if not k.upper().startswith(("PG", "VKA_", "LIBPQ", "LD_", "DYLD_", "LDAP"))
        and k.upper() not in exact
    }


def real_directory(path):
    """Reject symlinks in every path component, including the report parent."""
    require(path.is_absolute() and ".." not in path.parts, "absolute_path_required")
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        require(stat.S_ISDIR(current.lstat().st_mode), "real_directory_required")


def open_report(path):
    require(path.is_absolute() and ".." not in path.parts, "absolute_report_required")
    real_directory(path.parent)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)


def run_tool(binary, args, env, *, timeout=60):
    result = subprocess.run(
        [str(binary), *map(str, args)],
        env=env,
        cwd=env["DEV015_WORK_DIR"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )
    require(result.returncode == 0, "pg_tool_failed")
    return result.stdout


class OwnedCluster:
    """All connections and cleanup are bound to this process's fresh cluster."""

    def __init__(self, run_root, name, env):
        require(name in {"source", "target"}, "invalid_cluster_name")
        self.root = run_root / name
        self.root.mkdir(mode=0o700)
        self.identity = (self.root.stat().st_dev, self.root.stat().st_ino)
        self.token = uuid4().hex
        (self.root / MARKER).write_text(self.token)
        (self.root / MARKER).chmod(0o600)
        self.data = self.root / "data"
        self.socket = self.root / "socket"
        self.socket.mkdir(mode=0o700)
        self.log = run_root / (name + "-postgres.log")
        self.env = env
        self.started = False
        self.name = name

    def validate(self):
        real_directory(self.root)
        info = self.root.stat()
        require((info.st_dev, info.st_ino) == self.identity, "cluster_identity_changed")
        require(
            info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "cluster_permissions_changed",
        )
        marker = self.root / MARKER
        require(
            stat.S_ISREG(marker.lstat().st_mode) and marker.read_text() == self.token,
            "cluster_marker_changed",
        )

    def start(self):
        self.validate()
        run_tool(
            PG_BIN / "initdb",
            ["-D", self.data, "-U", "vka_backup", "-A", "trust", "--no-locale", "-E", "UTF8"],
            self.env,
        )
        with (self.data / "postgresql.conf").open("a") as stream:
            stream.write(
                "\nlisten_addresses = ''\nport = 5432\nunix_socket_permissions = 0700\n"
                f"unix_socket_directories = '{self.socket}'\n"
                "max_connections = 20\ntimezone = 'UTC'\n"
                "log_min_messages = fatal\nlog_min_error_statement = panic\n"
            )
        run_tool(PG_BIN / "pg_ctl", ["-D", self.data, "-l", self.log, "-w", "start"], self.env)
        self.started = True
        with self.connect("postgres") as conn:
            require(conn.execute("SHOW listen_addresses").fetchone() == ("",), "tcp_enabled")
            require(
                conn.execute("SHOW unix_socket_permissions").fetchone() == ("0700",),
                "socket_permissions_changed",
            )

    def dsn(self, database=DB_NAME):
        from psycopg.conninfo import make_conninfo

        require(
            database in {"postgres", DB_NAME, "vka_nonempty", "vka_missing"}, "unowned_database"
        )
        self.validate()
        return make_conninfo(
            host=str(self.socket),
            port=5432,
            user="vka_backup",
            dbname=database,
            connect_timeout=3,
            sslmode="disable",
            gssencmode="disable",
            options="-c timezone=UTC",
        )

    def connect(self, database=DB_NAME, *, autocommit=False):
        import psycopg

        return psycopg.connect(self.dsn(database), autocommit=autocommit)

    def create_database(self, database=DB_NAME):
        from psycopg import sql

        require(database in {DB_NAME, "vka_nonempty"}, "unowned_database")
        with self.connect("postgres", autocommit=True) as conn:
            conn.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(database))
            )

    def stop(self):
        self.validate()
        if self.started or (self.data / "postmaster.pid").exists():
            run_tool(
                PG_BIN / "pg_ctl",
                ["-D", self.data, "-m", "fast", "-w", "stop"],
                self.env,
                timeout=35,
            )
            self.started = False
        require(not (self.data / "postmaster.pid").exists(), "cluster_still_running")

    def cleanup(self):
        # Never remove a cluster after a failed stop/identity check.
        self.stop()
        self.validate()
        shutil.rmtree(self.root)
        return {"stopped": True, "directory_removed": True}


def inventory(cluster, database=DB_NAME):
    """Compare every non-system table, physical vector table and sequence.

    No row bodies escape. Keep PG's exact JSONB text: Python JSON float decoding
    would collapse distinct high-precision numbers. Sort rows independently of
    dump order. The sibling catalog helper uses only rollback-protected TEMP DDL.
    """
    from psycopg import sql

    result = {"tables": {}, "sequences": {}}
    with cluster.connect(database) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        result["catalog"] = load_snapshot_helper().snapshot_catalog(conn)
        relations = conn.execute(
            "SELECT n.nspname,c.relname,c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog','information_schema') "
            "AND n.nspname NOT LIKE 'pg_toast%%' AND n.nspname NOT LIKE 'pg_temp%%' "
            "AND c.relkind IN ('r','p','S') ORDER BY 1,2"
        ).fetchall()
        for schema, table, kind in relations:
            name = schema + "." + table
            identifier = sql.Identifier(schema, table)
            if kind == "S":
                value = conn.execute(
                    sql.SQL("SELECT last_value,is_called FROM {}").format(identifier)
                ).fetchone()
                result["sequences"][name] = list(value)
                continue
            rows = conn.execute(sql.SQL("SELECT to_jsonb(t)::text FROM {} t").format(identifier))
            normalized = sorted(row[0] for row in rows)
            columns = conn.execute(
                "SELECT a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull "
                "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped "
                "ORDER BY a.attnum",
                (schema, table),
            ).fetchall()
            result["tables"][name] = {
                "rows": len(normalized),
                "sha256": hashlib.sha256(canonical(normalized).encode()).hexdigest(),
                "columns_sha256": hashlib.sha256(canonical(columns).encode()).hexdigest(),
            }
    result["sha256"] = hashlib.sha256(canonical(result).encode()).hexdigest()
    return result


def ensure_empty_target(cluster, database=DB_NAME):
    import psycopg

    # Connect only through OwnedCluster, and distinguish missing from nonempty.
    try:
        with cluster.connect(database) as conn:
            count = conn.execute(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname NOT IN ('pg_catalog','information_schema') "
                "AND n.nspname NOT LIKE 'pg_toast%%' AND n.nspname NOT LIKE 'pg_temp%%'"
            ).fetchone()[0]
            schemas = conn.execute(
                "SELECT count(*) FROM pg_namespace WHERE nspname NOT IN "
                "('pg_catalog','information_schema','public') AND nspname NOT LIKE 'pg_%%'"
            ).fetchone()[0]
            other_objects = conn.execute(
                "SELECT (SELECT count(*) FROM pg_proc p JOIN pg_namespace n "
                "ON n.oid=p.pronamespace WHERE n.nspname='public') + "
                "(SELECT count(*) FROM pg_type t JOIN pg_namespace n "
                "ON n.oid=t.typnamespace WHERE n.nspname='public') + "
                "(SELECT count(*) FROM pg_extension WHERE extname<>'plpgsql') + "
                "(SELECT count(*) FROM pg_event_trigger)"
            ).fetchone()[0]
            require(count == 0 and schemas == 0 and other_objects == 0, "target_not_empty")
    except psycopg.OperationalError:
        raise VerificationError("target_unavailable") from None


def restore_archive(cluster, archive, expected_hash, database=DB_NAME):
    require(digest_file(archive) == expected_hash, "backup_checksum_mismatch")
    ensure_empty_target(cluster, database)
    run_tool(
        PG_BIN / "pg_restore",
        [
            "--exit-on-error",
            "--single-transaction",
            "--no-owner",
            "--no-privileges",
            "--dbname",
            cluster.dsn(database),
            archive,
        ],
        cluster.env,
    )


def expect_failure(code, action):
    try:
        action()
    except VerificationError as exc:
        require(str(exc) == code, "unexpected_negative_result")
        return {"status": "passed", "rejected_at": code}
    raise VerificationError("negative_was_accepted")


def synthetic_vector(source="live"):
    return [1.0, 0.0] + [0.0] * 1022 if source == "live" else [0.0, 1.0] + [0.0] * 1022


def seed(cluster):
    """Create real repository state; synthetic vectors are deliberately labelled."""
    from vka_core.billing import BillingRepository
    from vka_core.chat_store import ChatRepository
    from vka_core.import_jobs import ImportRepository
    from vka_core.index_lifecycle import IndexRepository
    from vka_core.queue import QueueRepository
    from vka_core.source_jobs import SourceRepository
    from vka_core.source_supervisor import parse_source
    from vka_core.workspace import WorkspaceRepository

    dsn = cluster.dsn()
    sources, imports, index = SourceRepository(dsn), ImportRepository(dsn), IndexRepository(dsn)
    sources.migrate()
    chat, billing = ChatRepository(dsn), BillingRepository(dsn)
    chat.migrate()
    billing.migrate()
    WorkspaceRepository(dsn).create_topic(OWNER, TOPIC, "合成恢复演练")
    originals = []
    deleted_chunk = None
    for source, media, raw in [
        ("live", "text/html", "<h1>合成资料</h1><p>资料与向量保存在PostgreSQL。</p>".encode()),
        ("deleted", "text/plain", "此合成来源稍后逻辑删除，恢复后不得复活。".encode()),
    ]:
        job = sources.submit_upload(OWNER, TOPIC, source, raw, media, "upload-" + source)
        task = sources.claim_source("backup-fixture")
        require(str(task["id"]) == job["task_id"], "source_claim_mismatch")
        parsed = parse_source(raw, media, lambda: True, threading.Event())
        sources.store_result(
            task["id"],
            task["lease_token"],
            source,
            raw,
            parsed,
            original_uri="upload:" + source,
            resolved_uri="upload:" + source,
            fetched_at=datetime.now(UTC).isoformat(),
        )
        sources.prepare_index(task["id"], task["lease_token"])
        child = imports.claim_import("backup-fixture")
        payload = imports.payload(child["id"], child["lease_token"])
        vectors = [
            synthetic_vector(doc["source_id"])
            for doc in payload["documents"]
            for _ in doc["chunks"]
        ]
        require(
            imports.publish(child["id"], child["lease_token"], vectors)["result_current"],
            "fixture_publication_failed",
        )
        document = next(doc for doc in payload["documents"] if doc["source_id"] == source)
        originals.append(
            {
                "source_id": source,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
                "version_sha256": document["version_sha256"],
            }
        )
        if source == "deleted":
            from vka_core.embedding_eval import PROFILE

            lease = index.acquire(OWNER, TOPIC, PROFILE)
            try:
                hits = index.search_leased(
                    OWNER, TOPIC, lease["lease_token"], PROFILE, synthetic_vector("deleted")
                )
                deleted_chunk = next(h["chunk_id"] for h in hits if h["source_id"] == "deleted")
            finally:
                index.release(OWNER, TOPIC, lease["lease_token"])
    require(index.delete_source(OWNER, TOPIC, "deleted"), "fixture_delete_failed")
    require(not index.delete_source(OWNER, TOPIC, "never-seen"), "unseen_tombstone_failed")
    chat.put_memory(OWNER, None, "preference", "旧合成偏好", 0)
    chat.put_memory(OWNER, None, "preference", "更正后的合成偏好", 1)
    chat.put_memory(OWNER, TOPIC, "removed", "待删除的合成记忆", 0)
    chat.delete_memory(OWNER, TOPIC, "removed", 1)
    policy = {
        "provider": "deepseek",
        "model_id": "synthetic-model",
        "endpoint": "https://api.deepseek.com",
        "price_version": "synthetic-v1",
        "input_price_microusd_per_million": 1_000_000,
        "output_price_microusd_per_million": 2_000_000,
        "monthly_limit_microusd": 1000,
        "topic_limit_microusd": 1000,
        "call_limit_microusd": 1000,
        "input_token_limit": 1000,
        "output_token_limit": 100,
        "allowed_data": ["question", "evidence"],
        "expires_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    }
    billing.put_policy(OWNER, TOPIC, policy, 0, 0)
    conversations, admissions, responses = {}, {}, {}
    for kind in ("settled", "unknown", "dispatching"):
        cid = str(uuid4())
        chat.create_conversation(OWNER, TOPIC, cid, "合成会话")
        begun = chat.begin(OWNER, TOPIC, cid, kind, "合成恢复问题", str(uuid4()))
        context = chat.context(OWNER, TOPIC, cid)
        admitted = billing.admit(
            OWNER,
            TOPIC,
            begun["response"]["response_id"],
            begun["token"],
            context["snapshot"],
            context["revision"],
            1,
            "synthetic-model",
            "f" * 64,
            ["question"],
            10,
            5,
        )
        if kind == "settled":
            billing.settle(
                OWNER,
                admitted["operation"]["operation_id"],
                admitted["dispatch_token"],
                4,
                2,
                "fixture-settlement",
            )
            result = {
                "status": "insufficient_evidence",
                "answer": "合成恢复回答。🧪" * 150,
                "citations": [],
                "snapshot": context["snapshot"],
                "context_revision": context["revision"],
                "context_limited": False,
                "usage": {"input_tokens": 4, "output_tokens": 2},
                "model_id": "synthetic-model",
            }
            require(
                chat.finish(
                    OWNER,
                    TOPIC,
                    begun["response"]["response_id"],
                    begun["token"],
                    result,
                    context["snapshot"],
                    context["revision"],
                ),
                "fixture_chat_failed",
            )
        elif kind == "unknown":
            billing.mark_unknown(
                OWNER, admitted["operation"]["operation_id"], admitted["dispatch_token"]
            )
        conversations[kind], responses[kind] = cid, begun
        admissions[kind] = admitted
    queue = QueueRepository(dsn)
    done = queue.enqueue("fixture-complete")
    claimed = queue.claim("backup-fixture")
    require(claimed["id"] == done["id"], "queue_claim_mismatch")
    require(queue.complete(claimed["id"], claimed["lease_token"]), "queue_complete_failed")
    queued = queue.enqueue("fixture-pending")
    # Diagnostic fixtures supplement repository-created business facts. They
    # exercise exact JSONB/numeric values and actual nonempty sequence state.
    with cluster.connect() as conn:
        conn.execute("CREATE SCHEMA vka_restore_probe")
        conn.execute(
            "CREATE TABLE vka_restore_probe.precision ("
            "id bigint GENERATED ALWAYS AS IDENTITY (START WITH 101 INCREMENT BY 7) PRIMARY KEY,"
            "payload jsonb NOT NULL,exact_value numeric(30,20) NOT NULL)"
        )
        conn.execute(
            "INSERT INTO vka_restore_probe.precision(payload,exact_value) VALUES "
            "('{\"value\":0.10000000000000000001}',0.10000000000000000001),"
            "('{\"value\":0.10000000000000000002}',0.10000000000000000002)"
        )
        conn.execute("CREATE SEQUENCE vka_restore_probe.uncalled START WITH 700 INCREMENT BY 3")
    return {
        "originals": originals,
        "deleted_chunk": deleted_chunk,
        "conversations": conversations,
        "responses": responses,
        "admissions": admissions,
        "queue_ids": [done["id"], queued["id"]],
    }


def read_facts(cluster, state, *, include_stream=True):
    """Public reads plus direct raw-byte verification; no outbound execution."""
    from vka_core.billing import BillingRepository
    from vka_core.chat_store import ChatRepository
    from vka_core.chat_stream import ChatStreamRepository, cursor
    from vka_core.queue import QueueRepository
    from vka_core.source_jobs import SourceRepository

    dsn = cluster.dsn()
    chat, billing, sources = ChatRepository(dsn), BillingRepository(dsn), SourceRepository(dsn)
    histories = {
        kind: chat.history(OWNER, TOPIC, cid) for kind, cid in state["conversations"].items()
    }
    memories = {"owner": chat.list_memories(OWNER, None), "topic": chat.list_memories(OWNER, TOPIC)}
    require(len(memories["owner"]) == 1 and not memories["topic"], "memory_resurrected")
    rid = state["responses"]["settled"]["response"]["response_id"]
    stream_state = {}
    if include_stream:
        streams = ChatStreamRepository(dsn)
        events = streams.events(OWNER, TOPIC, rid, cursor(rid, 0), limit=128)
        snap = streams.snapshot(OWNER, TOPIC, rid)
        require(
            events["done"]
            and "".join(e["text"] for e in events["events"] if e["kind"] == "text") == snap["text"],
            "event_text_mismatch",
        )
        stream_state = {"events": events, "stream": snap}
    operations = {
        kind: billing.operation_for_response(OWNER, TOPIC, value["response"]["response_id"])
        for kind, value in state["responses"].items()
    }
    require(
        {k: v["state"] for k, v in operations.items()}
        == {"settled": "settled", "unknown": "unknown", "dispatching": "dispatching"},
        "external_result_changed",
    )
    summary = billing.summary(OWNER, TOPIC)
    require(
        tuple(summary[k] for k in ("spent", "reserved", "topic_spent", "topic_reserved"))
        == (8, 40, 8, 40),
        "billing_balance_changed",
    )
    originals, provenance = [], []
    with cluster.connect() as conn:
        for row in state["originals"]:
            raw = conn.execute(
                "SELECT raw FROM vka_source.artifacts WHERE owner_id=%s AND scope_id=%s "
                "AND sha256=%s",
                (OWNER, TOPIC, row["sha256"]),
            ).fetchone()[0]
            require(
                len(raw) == row["bytes"] and hashlib.sha256(raw).hexdigest() == row["sha256"],
                "original_bytes_changed",
            )
            originals.append(row)
            info = sources.provenance(OWNER, TOPIC, row["source_id"], row["version_sha256"])
            require((info is None) == (row["source_id"] == "deleted"), "provenance_resurrected")
            provenance.append(info)
        tombstones = conn.execute(
            "SELECT source_id,deleted FROM vka_vector.sources WHERE owner_id=%s AND scope_id=%s "
            "ORDER BY source_id",
            (OWNER, TOPIC),
        ).fetchall()
        require(
            ("deleted", True) in tombstones and ("never-seen", True) in tombstones,
            "tombstone_missing",
        )
    queue = QueueRepository(dsn)
    return {
        "histories": histories,
        "memories": memories,
        **stream_state,
        "operations": operations,
        "billing": summary,
        "originals": originals,
        "provenance": provenance,
        "tombstones": tombstones,
        "queue": [(queue.get(tid), queue.events(tid)) for tid in state["queue_ids"]],
    }


def read_index(cluster, state):
    from vka_core.embedding_eval import PROFILE
    from vka_core.index_lifecycle import IndexRepository

    index = IndexRepository(cluster.dsn())
    lease = index.acquire(OWNER, TOPIC, PROFILE)
    try:
        hits = index.search_leased(OWNER, TOPIC, lease["lease_token"], PROFILE, synthetic_vector())
        require(hits and {h["source_id"] for h in hits} == {"live"}, "deleted_search_hit")
        ids = [h["chunk_id"] for h in hits]
        resolved = index.resolve_current_snapshot(OWNER, TOPIC, lease["lease_token"], PROFILE, ids)
        require([r["chunk_id"] for r in resolved] == ids, "resolve_missing")
        require(
            index.resolve_leased(
                OWNER, TOPIC, lease["lease_token"], PROFILE, [state["deleted_chunk"]]
            )
            == [],
            "deleted_citation_revived",
        )
        return {
            "hits": hits,
            "resolved": resolved,
            "snapshot": {
                k: lease[k]
                for k in ("generation_id", "profile_id", "index_revision", "data_revision")
            },
        }
    finally:
        index.release(OWNER, TOPIC, lease["lease_token"])


def verify_no_redispatch(cluster, state):
    from vka_core.billing import BillingRepository

    billing = BillingRepository(cluster.dsn())
    for kind in ("unknown", "dispatching"):
        started = state["responses"][kind]
        replay = billing.admit(
            OWNER,
            TOPIC,
            started["response"]["response_id"],
            started["token"],
            state["admissions"][kind]["operation"]["snapshot"],
            state["admissions"][kind]["operation"]["context_revision"],
            1,
            "synthetic-model",
            "f" * 64,
            ["question"],
            10,
            5,
        )
        require(
            not replay["created"]
            and "dispatch_token" not in replay
            and replay["operation"]["state"] == kind,
            "unfinished_call_redispatched",
        )


def verify_tombstone_fencing(cluster):
    from vka_core.source_jobs import SourceJobError, SourceRepository

    before = inventory(cluster)
    try:
        SourceRepository(cluster.dsn()).submit_upload(
            OWNER, TOPIC, "deleted", b"synthetic late upload", "text/plain", "late-deleted"
        )
    except SourceJobError as exc:
        require(exc.code == "snapshot_stale", "unexpected_tombstone_failure")
    else:
        raise VerificationError("deleted_source_recreated")
    require(inventory(cluster) == before, "late_upload_changed_facts")


def rebuild(cluster, model_root, assets):
    from vka_core.embedding_eval import ASSETS_SHA256, PROFILE, REVISION
    from vka_core.import_jobs import ImportRepository, documents_from_bytes
    from vka_core.index_lifecycle import IndexRepository
    from vka_core.local_encoding import encode_vectors
    from vka_core.local_search import SearchService
    from vka_core.model_assets import load_manifest, verify_assets

    manifest = load_manifest(assets)
    require(
        digest_file(assets) == ASSETS_SHA256 and manifest.revision == REVISION,
        "model_manifest_not_frozen",
    )
    verified = verify_assets(model_root, manifest)
    # Complete old live facts, not a subset and not a new synthetic topic.
    with cluster.connect() as conn:
        rows = conn.execute(
            "SELECT s.source_id,v.normalized_text FROM vka_vector.sources s "
            "JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
            "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted ORDER BY s.source_id",
            (OWNER, TOPIC),
        ).fetchall()
    require(rows and {r[0] for r in rows} == {"live"}, "rebuild_fact_coverage")
    documents = documents_from_bytes(
        [{"source_id": source, "raw": text.encode()} for source, text in rows]
    )
    repo = ImportRepository(cluster.dsn())
    task = repo.submit(OWNER, TOPIC, documents, "restored-real-bge-rebuild")
    claimed = repo.claim_import("backup-rebuild")
    require(str(claimed["id"]) == task["task_id"], "rebuild_claim_mismatch")
    payload = repo.payload(claimed["id"], claimed["lease_token"])
    started = time.monotonic()
    vectors = encode_vectors(
        [c["text"] for doc in payload["documents"] for c in doc["chunks"]],
        model_root,
        assets,
        lambda: repo.heartbeat(claimed["id"], claimed["lease_token"]),
        threading.Event(),
    )
    require(
        repo.publish(claimed["id"], claimed["lease_token"], vectors)["result_current"],
        "rebuild_publication_failed",
    )
    service = SearchService(IndexRepository(cluster.dsn()), model_root, assets)
    try:
        result = service.search(OWNER, TOPIC, "资料和向量保存在什么数据库？", k=5)
        require(
            result["evidence"] and {r["source_id"] for r in result["evidence"]} == {"live"},
            "real_search_failed",
        )
        snapshot = {k: v for k, v in result["snapshot"].items() if k != "profile_id"}
        resolved = service.resolve(
            OWNER, TOPIC, snapshot, [h["chunk_id"] for h in result["evidence"]]
        )
        require(not resolved["missing_chunk_ids"], "real_resolve_failed")
    finally:
        service.close()
    return {
        "status": "passed",
        "profile_id": PROFILE,
        "model_revision": REVISION,
        "assets_sha256": ASSETS_SHA256,
        "assets": verified,
        "coverage": "all_restored_live_facts",
        "sources": len(rows),
        "chunks": len(vectors),
        "seconds": round(time.monotonic() - started, 3),
        "search_and_resolve": True,
        "model_approval": False,
    }


def negative_probes(target, archive, backup_hash, run_root):
    results = {}
    corrupt = run_root / "corrupt.dump"
    shutil.copyfile(archive, corrupt)
    with corrupt.open("r+b") as stream:
        stream.write(b"BAD!!")
    empty_before = inventory(target)
    results["checksum_tamper"] = expect_failure(
        "backup_checksum_mismatch", lambda: restore_archive(target, corrupt, backup_hash)
    )
    results["missing_target"] = expect_failure(
        "target_unavailable", lambda: restore_archive(target, archive, backup_hash, "vka_missing")
    )
    target.create_database("vka_nonempty")
    with target.connect("vka_nonempty") as conn:
        conn.execute("CREATE TABLE public.must_survive (value integer)")
        conn.execute("INSERT INTO public.must_survive VALUES (17)")
    sentinel = inventory(target, "vka_nonempty")
    results["nonempty_target"] = expect_failure(
        "target_not_empty", lambda: restore_archive(target, archive, backup_hash, "vka_nonempty")
    )
    require(inventory(target, "vka_nonempty") == sentinel, "nonempty_target_changed")
    # Correct checksum of a genuinely broken custom archive reaches pg_restore;
    # a single transaction must leave the owned empty target unchanged.
    truncated = run_root / "truncated.dump"
    data = archive.read_bytes()
    truncated.write_bytes(data[: len(data) // 2])
    results["restore_failure_rollback"] = expect_failure(
        "pg_tool_failed", lambda: restore_archive(target, truncated, digest_file(truncated))
    )
    require(inventory(target) == empty_before, "failed_restore_left_objects")
    results["restore_failure_rollback"]["empty_target_unchanged"] = True
    for path in (corrupt, truncated):
        path.unlink()
    return results


def execute(report, args):
    run_root = None
    clusters = []
    previous_env = dict(os.environ)
    stage = "environment"
    report["restore"] = {"status": "not_run"}
    report["rebuild"] = {"status": "pending" if args.model_root else "not_requested"}
    try:
        # Before importing psycopg or project settings, replace inherited config.
        env = clean_environment(previous_env)
        os.environ.clear()
        os.environ.update(env)
        real_directory(EVIDENCE.parent)
        EVIDENCE.mkdir(mode=0o700, exist_ok=True)
        real_directory(EVIDENCE)
        info = EVIDENCE.stat()
        require(info.st_uid == os.getuid(), "evidence_not_owned")
        EVIDENCE.chmod(0o700)
        run_root = Path(tempfile.mkdtemp(prefix="run-", dir=EVIDENCE))
        report["evidence_directory"] = str(run_root)
        task_config = run_root / "config"
        task_config.mkdir(mode=0o700)
        passfile = task_config / "empty.pgpass"
        passfile.touch(mode=0o600)
        servicefile = task_config / "empty.pg_service.conf"
        servicefile.touch(mode=0o600)
        env.update(
            DEV015_WORK_DIR=str(task_config),
            PGPASSFILE=str(passfile),
            PGSERVICEFILE=str(servicefile),
            PGSYSCONFDIR=str(task_config),
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            TOKENIZERS_PARALLELISM="false",
        )
        os.environ.update(env)
        stage = "prerequisites"
        report["snapshot_helper_sha256"] = load_snapshot_helper().source_sha256
        versions = {}
        for name in TOOLS:
            binary = PG_BIN / name
            require(binary.is_file() and os.access(binary, os.X_OK), "pg17_binary_missing")
            value = run_tool(binary, ["--version"], env).decode().strip()
            require(" 17." in value, "pg17_required")
            versions[name] = value
        report["prerequisites"] = {
            "pg_tools": versions,
            "python": platform.python_version(),
            "packages": {
                p: importlib.metadata.version(p) for p in ("psycopg", "pydantic", "pypdf", "jieba")
            },
            "uv_lock_sha256": digest_file(ROOT / "uv.lock"),
            "model_weights_in_backup": False,
            "redis_in_backup": False,
            "model_assets_required_for_basic_restore": False,
        }
        stage = "source_cluster_init"
        source = OwnedCluster(run_root, "source", env)
        clusters.append(source)
        source.start()
        source.create_database()
        stage = "seed_repository_fixtures"
        state = seed(source)
        before_facts = read_facts(source, state)
        before_index = read_index(source, state)
        before = inventory(source)
        require(
            before["sequences"]
            == {
                "vka_restore_probe.precision_id_seq": [108, True],
                "vka_restore_probe.uncalled": [700, False],
            },
            "nonempty_sequence_fixture_failed",
        )
        report["source_inventory"] = before
        report["originals"] = state["originals"]
        with source.connect() as conn:
            migrations = {}
            from psycopg import sql

            for schema in ("vka_vector", "vka_queue", "vka_chat", "vka_billing"):
                migrations[schema] = conn.execute(
                    sql.SQL("SELECT version,checksum FROM {}.migrations ORDER BY version").format(
                        sql.Identifier(schema)
                    )
                ).fetchall()
            report["migrations"] = migrations
            report["pgvector_version"] = conn.execute(
                "SELECT extversion FROM pg_extension WHERE extname='vector'"
            ).fetchone()[0]
        stage = "pg_dump"
        archive = run_root / "backup.dump"
        backup_at = datetime.now(UTC).isoformat()
        started = time.monotonic()
        run_tool(
            PG_BIN / "pg_dump",
            [
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "--file",
                archive,
                "--dbname",
                source.dsn(),
            ],
            env,
        )
        archive.chmod(0o600)
        backup_hash = digest_file(archive)
        report["backup"] = {
            "format": "pg_dump_custom",
            "sha256": backup_hash,
            "bytes": archive.stat().st_size,
            "write_stopped_at": backup_at,
            "seconds": round(time.monotonic() - started, 3),
        }
        require(inventory(source) == before, "writes_during_backup")
        stage = "source_cluster_stop"
        source.stop()
        import psycopg

        try:
            with source.connect():
                pass
        except psycopg.OperationalError:
            report["source_unreachable_after_stop"] = True
        else:
            raise VerificationError("source_still_reachable")
        stage = "target_cluster_init"
        target = OwnedCluster(run_root, "target", env)
        clusters.append(target)
        target.start()
        target.create_database()
        require(source.socket != target.socket and source.data != target.data, "same_cluster")
        stage = "negative_restore_probes"
        report["negative_checks"] = negative_probes(target, archive, backup_hash, run_root)
        stage = "pg_restore"
        started = time.monotonic()
        restore_archive(target, archive, backup_hash)
        report["restore_seconds"] = round(time.monotonic() - started, 3)
        stage = "restore_inventory_compare"
        after = inventory(target)
        report["restored_inventory"] = after
        require(after == before, "restored_inventory_mismatch")
        stage = "restored_repository_reads"
        require(read_facts(target, state) == before_facts, "restored_facts_mismatch")
        verify_no_redispatch(target, state)
        verify_tombstone_fencing(target)
        require(read_index(target, state) == before_index, "restored_index_mismatch")
        require(inventory(target) == before, "verification_changed_restored_facts")
        report["restore"] = {
            "status": "passed",
            "all_table_contents_equal": True,
            "sequence_state_equal": True,
            "sequence_count": len(before["sequences"]),
            "schema_catalog_equal": True,
            "content_encoding": "postgres_to_jsonb_text",
            "original_bytes_equal": True,
            "public_repository_reads_equal": True,
            "old_index_search_and_resolve_equal": True,
            "tombstones_not_resurrected": True,
            "spent_microusd": 8,
            "reserved_microusd": 40,
            "unknown_reserved_microusd": 20,
            "dispatching_reserved_microusd": 20,
            "unfinished_calls_not_redispatched": True,
            "late_upload_to_deleted_source_rejected": True,
            "base_vectors": "synthetic_unit_vectors_not_BGE",
        }
        if args.model_root:
            stage = "real_bge_rebuild"
            protected = {
                k: v
                for k, v in after["tables"].items()
                if k.startswith(("vka_chat.", "vka_billing.", "vka_source."))
                or k in {"vka_vector.sources", "vka_vector.versions", "vka_vector.chunks"}
            }
            report["rebuild"] = rebuild(target, args.model_root, args.assets)
            current = inventory(target)
            require(
                all(current["tables"][k] == v for k, v in protected.items()),
                "rebuild_changed_facts_or_ledger",
            )
            # Recheck durable originals, audit text, memories and unknown amounts.
            require(
                read_facts(target, state, include_stream=False)
                == {k: v for k, v in before_facts.items() if k not in {"events", "stream"}},
                "rebuild_changed_public_facts",
            )
            read_index(target, state)
            verify_no_redispatch(target, state)
            # A same-facts index switch preserves audit events but invalidates
            # their old delivery snapshot; it must not silently replay them.
            from vka_core.chat_stream import ChatStreamRepository, StreamError

            rid = state["responses"]["settled"]["response"]["response_id"]
            try:
                ChatStreamRepository(target.dsn()).snapshot(OWNER, TOPIC, rid)
            except StreamError as exc:
                require(exc.code == "snapshot_changed", "unexpected_stale_chat_result")
            else:
                raise VerificationError("stale_chat_snapshot_replayed")
            report["rebuild"]["old_chat_delivery_snapshot_invalidated"] = True
        report["status"] = "passed"
        report["stage"] = "complete"
    except BaseException as exc:
        if stage == "real_bge_rebuild":
            report["rebuild"] = {"status": "failed"}
        report.update(
            status="failed",
            stage=stage,
            error_code=str(exc) if isinstance(exc, VerificationError) else "verification_failed",
            exception_type=type(exc).__name__,
            failure_locations=[
                {"file": Path(f.filename).name, "function": f.name, "line": f.lineno}
                for f in traceback.extract_tb(exc.__traceback__)
            ],
        )
    finally:
        report["cleanup"] = {}
        for cluster in reversed(clusters):
            try:
                report["cleanup"][cluster.name] = cluster.cleanup()
            except BaseException:
                report["cleanup"][cluster.name] = {"stopped": False, "directory_removed": False}
                report["cleanup_failed"] = True
                if report.get("status") == "passed":
                    report.update(
                        status="failed", stage="cleanup", error_code="owned_cleanup_failed"
                    )
        if run_root and not report.get("cleanup_failed"):
            for filename in ("backup.dump", "corrupt.dump", "truncated.dump"):
                (run_root / filename).unlink(missing_ok=True)
            shutil.rmtree(run_root / "config", ignore_errors=True)
        os.environ.clear()
        os.environ.update(previous_env)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--model-root", type=Path)
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args(argv)
    if bool(args.model_root) != bool(args.assets):
        parser.error("--model-root and --assets must be supplied together")
    try:
        fd = open_report(args.report)
    except (OSError, VerificationError):
        print("A new absolute report in an existing real directory is required.", file=sys.stderr)
        return 2
    report = {
        "schema_version": 1,
        "status": "failed",
        "stage": "initialization",
        "baseline_supplied_by_task": BASELINE,
        "script_sha256": digest_file(Path(__file__)),
        "started_at": datetime.now(UTC).isoformat(),
        "corpus": "synthetic_only",
        "external_fetches": 0,
        "supplier_calls": 0,
        "business_workers_started": 0,
        "limitations": [
            "Quiescent synthetic drill; not production RPO or quality acceptance.",
            "Stop API/workers and reconcile post-backup deletion/cost events before "
            "real recovery. Old backups can lose newer facts; retention is user-owned.",
        ],
    }
    previous_handlers = {}

    def interrupted(signum, frame):
        raise VerificationError("interrupted")

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, interrupted)
        execute(report, args)
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        report["finished_at"] = datetime.now(UTC).isoformat()
        with os.fdopen(fd, "w") as stream:
            json.dump(report, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    print(f"Backup/restore verification: {report['status']}; stage={report['stage']}")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
