"""Explicit topic-content erasure, with financial state and restore tombstones retained.

This clears live application data, not filesystem remnants, WAL or external backups.
No network call, cache command, file write or automatic backup deletion occurs here.
"""

import hashlib
import json
from datetime import datetime
from uuid import UUID

from psycopg import sql
from psycopg.types.json import Jsonb

from vka_core.billing import BillingRepository, _private_receipt_key
from vka_core.chat_store import ChatRepository
from vka_core.vector_store import VectorRepository, _digest, _identifier, _physical_table
from vka_core.workspace import WorkspaceError, WorkspaceRepository

RETAINED = ["billing_audit", "owner_profile", "deletion_receipt", "external_backups"]


def canonical_hash(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def request_key(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("canonical UUID required")
    return value


class PrivacyRepository(WorkspaceRepository):
    def migrate(self):
        super().migrate()
        ChatRepository(self._dsn).migrate()
        BillingRepository(self._dsn).migrate()

    @staticmethod
    def _lock(conn, owner, topic):
        revision = ChatRepository._owner(conn, owner)
        VectorRepository._lock_scope(conn, owner, topic, allow_purged=True)
        scope = conn.execute(
            "SELECT * FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s FOR UPDATE",
            (owner, topic),
        ).fetchone()
        if scope is None:
            raise WorkspaceError("not_found")
        return revision, scope

    @staticmethod
    def _counts(conn, owner, topic):
        counts = {}
        for name, table, column in (
            ("sources", "vka_vector.sources", "scope_id"),
            ("conversations", "vka_chat.conversations", "topic_id"),
            ("messages", "vka_chat.messages", "topic_id"),
            ("memory_versions", "vka_chat.memory_versions", "scope_key"),
            ("knowledge_proposals", "vka_chat.knowledge_proposals", "topic_id"),
        ):
            # Identifiers are constants above, never request input.
            counts[name] = conn.execute(
                sql.SQL("SELECT count(*) AS n FROM {} WHERE owner_id=%s AND {}=%s").format(
                    sql.Identifier(*table.split(".")), sql.Identifier(column)
                ),
                (owner, topic),
            ).fetchone()["n"]
        counts["raw_bytes"] = conn.execute(
            "SELECT COALESCE(sum(octet_length(raw)),0) AS n FROM vka_source.artifacts "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        ).fetchone()["n"]
        counts["pending_tasks"] = conn.execute(
            "SELECT count(*) AS n FROM vka_queue.tasks WHERE state IN ('queued','running') "
            "AND id IN (SELECT task_id FROM vka_queue.import_jobs "
            "WHERE owner_id=%s AND scope_id=%s UNION SELECT task_id FROM vka_source.runs "
            "WHERE owner_id=%s AND scope_id=%s)",
            (owner, topic, owner, topic),
        ).fetchone()["n"]
        return counts

    def _preview(self, conn, owner, topic, revision, scope):
        counts = self._counts(conn, owner, topic)
        latest = conn.execute(
            "SELECT max(updated_at) AS t FROM vka_chat.responses WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        ).fetchone()["t"]
        digest = canonical_hash(
            dict(
                owner_id=owner,
                topic_id=topic,
                context_revision=revision,
                data_revision=scope["data_revision"],
                index_revision=scope["index_revision"],
                latest_response=latest.isoformat() if latest else None,
                counts=counts,
                purged=scope["privacy_purged"],
            )
        )
        return dict(
            topic_id=topic,
            purged=scope["privacy_purged"],
            confirmation_sha256=digest,
            counts=counts,
            retained=list(RETAINED),
        )

    def preview(self, owner_id, topic_id):
        owner, topic = map(_identifier, (owner_id, topic_id))
        with self._transaction() as conn:
            revision, scope = self._lock(conn, owner, topic)
            return self._preview(conn, owner, topic, revision, scope)

    @staticmethod
    def _record(conn, owner, topic):
        return conn.execute(
            "SELECT * FROM vka_privacy.topic_purges WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        ).fetchone()

    @staticmethod
    def _receipt(row):
        return dict(
            topic_id=row["topic_id"],
            key=str(row["request_key"]),
            state="purged",
            purged_at=row["purged_at"].isoformat(),
            retained=list(RETAINED),
            backup_cleanup_required=True,
        )

    def get_purge(self, owner_id, topic_id, key):
        owner, topic = map(_identifier, (owner_id, topic_id))
        key = request_key(key)
        with self._transaction() as conn:
            self._lock(conn, owner, topic)
            row = self._record(conn, owner, topic)
            if not row or str(row["request_key"]) != key:
                raise WorkspaceError("not_found")
            return self._receipt(row)

    def purge(
        self, owner_id, topic_id, key, expected_sha256, confirm_topic_id, acknowledge_backups
    ):
        owner, topic = map(_identifier, (owner_id, topic_id))
        key, expected = request_key(key), _digest(expected_sha256)
        if confirm_topic_id != topic or acknowledge_backups is not True:
            raise ValueError("explicit topic and backup confirmation required")
        with self._transaction() as conn:
            revision, scope = self._lock(conn, owner, topic)
            existing = self._record(conn, owner, topic)
            if existing:
                if str(existing["request_key"]) != key:
                    raise WorkspaceError("idempotency_conflict")
                return self._receipt(existing)
            if (
                self._preview(conn, owner, topic, revision, scope)["confirmation_sha256"]
                != expected
            ):
                raise WorkspaceError("version_conflict")
            if conn.execute(
                "SELECT 1 FROM vka_privacy.topic_purges WHERE owner_id=%s AND request_key=%s",
                (owner, key),
            ).fetchone():
                raise WorkspaceError("idempotency_conflict")
            self._erase(conn, owner, topic)
            row = conn.execute(
                "INSERT INTO vka_privacy.topic_purges(owner_id,topic_id,request_key) "
                "VALUES (%s,%s,%s) RETURNING *",
                (owner, topic, key),
            ).fetchone()
            return self._receipt(row)

    def _erase(self, conn, owner, topic):
        tasks = conn.execute(
            "SELECT t.* FROM vka_queue.tasks t WHERE id IN ("
            "SELECT task_id FROM vka_queue.import_jobs WHERE owner_id=%s AND scope_id=%s UNION "
            "SELECT task_id FROM vka_source.runs WHERE owner_id=%s AND scope_id=%s) "
            "ORDER BY id FOR UPDATE",
            (owner, topic, owner, topic),
        ).fetchall()
        for task in tasks:
            if task["state"] in ("queued", "running"):
                self._terminal(conn, task, "cancelled")
        conn.execute(
            "UPDATE vka_billing.grants SET active=false,version=version+1 "
            "WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        )
        # Preserve the frozen numerical prices needed to settle late usage, but
        # remove user-supplied model/price labels from current and historical specs.
        for table in ("grants", "operations"):
            conn.execute(
                sql.SQL(
                    "UPDATE vka_billing.{} SET spec=spec||%s WHERE owner_id=%s AND topic_id=%s"
                ).format(sql.Identifier(table)),
                (
                    Jsonb({"model_id": "privacy-redacted", "price_version": "privacy-redacted"}),
                    owner,
                    topic,
                ),
            )
        conn.execute(
            "UPDATE vka_billing.operations SET snapshot=NULL,payload_sha256=repeat('0',64) "
            "WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        )
        receipts = conn.execute(
            "SELECT r.receipt_key FROM vka_billing.receipts r "
            "JOIN vka_billing.operations o USING(operation_id) "
            "WHERE o.owner_id=%s AND o.topic_id=%s",
            (owner, topic),
        ).fetchall()
        for receipt in receipts:
            conn.execute(
                "UPDATE vka_billing.receipts SET receipt_key=%s "
                "WHERE owner_id=%s AND receipt_key=%s",
                (
                    _private_receipt_key(owner, receipt["receipt_key"]),
                    owner,
                    receipt["receipt_key"],
                ),
            )
        conn.execute(
            "UPDATE vka_chat.responses SET state='cancelled',token=NULL,error_code='topic_purged' "
            "WHERE owner_id=%s AND topic_id=%s AND state='running'",
            (owner, topic),
        )
        # Keep response IDs referenced by the financial ledger, never their text.
        conn.execute(
            "UPDATE vka_chat.responses SET question='',key='purged-'||response_id::text,"
            "request_hash=repeat('0',64),snapshot=NULL,"
            "result=CASE WHEN result IS NULL THEN NULL ELSE "
            '\'{"status":"insufficient_evidence","answer":"","citations":[]}\'::jsonb END '
            "WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_chat.response_events WHERE response_id IN "
            "(SELECT response_id FROM vka_chat.responses WHERE owner_id=%s AND topic_id=%s)",
            (owner, topic),
        )
        for table, column in (
            ("messages", "topic_id"),
            ("memory_heads", "scope_key"),
            ("memory_versions", "scope_key"),
            ("knowledge_proposals", "topic_id"),
        ):
            conn.execute(
                sql.SQL("DELETE FROM vka_chat.{} WHERE owner_id=%s AND {}=%s").format(
                    sql.Identifier(table), sql.Identifier(column)
                ),
                (owner, topic),
            )
        conn.execute(
            "UPDATE vka_chat.conversations SET deleted=true,title='',next_seq=0,"
            "updated_at=clock_timestamp() WHERE owner_id=%s AND topic_id=%s",
            (owner, topic),
        )
        # Monetary fields remain unchanged. User-supplied reconciliation prose can
        # contain private content; redact only that prose, not the settlement.
        conn.execute(
            "UPDATE vka_billing.receipts r SET event=(event-'reason'-'actor')||"
            "'{\"privacy_redacted\":true}'::jsonb FROM vka_billing.operations o "
            "WHERE r.operation_id=o.operation_id AND o.owner_id=%s AND o.topic_id=%s "
            "AND (event ? 'reason' OR event ? 'actor')",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        conn.execute(
            "DELETE FROM vka_research.policies WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        for table in ("items", "requests", "runs"):
            condition = "task_id=ANY(%s)" if table == "requests" else "owner_id=%s AND scope_id=%s"
            args = ([t["id"] for t in tasks],) if table == "requests" else (owner, topic)
            conn.execute(
                sql.SQL("DELETE FROM vka_source.{} WHERE " + condition).format(
                    sql.Identifier(table)
                ),
                args,
            )
        for table in ("artifacts", "policies"):
            conn.execute(
                sql.SQL("DELETE FROM vka_source.{} WHERE owner_id=%s AND scope_id=%s").format(
                    sql.Identifier(table)
                ),
                (owner, topic),
            )
        conn.execute(
            "DELETE FROM vka_queue.source_removals WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_queue.import_jobs WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        task_ids = [t["id"] for t in tasks]
        conn.execute("DELETE FROM vka_queue.events WHERE task_id=ANY(%s)", (task_ids,))
        conn.execute("DELETE FROM vka_queue.tasks WHERE id=ANY(%s)", (task_ids,))
        generations = conn.execute(
            "SELECT generation_id,physical_table FROM vka_vector.generations "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        ).fetchall()
        for generation in generations:
            table = _physical_table(generation["generation_id"], generation["physical_table"])
            conn.execute(sql.SQL("DROP TABLE vka_vector.{}").format(sql.Identifier(table)))
        conn.execute(
            "DELETE FROM vka_vector.reader_leases WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        conn.execute(
            "UPDATE vka_vector.scopes SET active_generation_id=NULL,"
            "index_revision=index_revision+1 "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_vector.generations WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        conn.execute(
            "UPDATE vka_vector.sources SET current_version_id=NULL,deleted=true "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_vector.chunks WHERE version_id IN "
            "(SELECT version_id FROM vka_vector.versions WHERE owner_id=%s AND scope_id=%s)",
            (owner, topic),
        )
        conn.execute(
            "DELETE FROM vka_vector.versions WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        conn.execute(
            "DELETE FROM vka_vector.sources WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        conn.execute(
            "DELETE FROM vka_vector.topic_labels WHERE owner_id=%s AND scope_id=%s", (owner, topic)
        )
        ChatRepository._bump(conn, owner)
        conn.execute(
            "UPDATE vka_vector.scopes SET privacy_purged=true WHERE owner_id=%s AND scope_id=%s",
            (owner, topic),
        )

    def manifest(self, owner_id, topic_id):
        owner, topic = map(_identifier, (owner_id, topic_id))
        with self._transaction() as conn:
            self._lock(conn, owner, topic)
            record = self._record(conn, owner, topic)
            if record is None:
                raise WorkspaceError("not_found")
            instance = conn.execute("SELECT instance_id FROM vka_privacy.instance").fetchone()
            value = dict(
                schema_version=1,
                instance_id=str(instance["instance_id"]),
                owner_id=owner,
                topic_id=topic,
                key=str(record["request_key"]),
                purged_at=record["purged_at"].isoformat(),
            )
            return {**value, "manifest_sha256": canonical_hash(value)}

    def replay(
        self, owner_id, manifest, confirm_instance_id, confirm_topic_id, acknowledge_restore
    ):
        """Explicit operator replay in a stopped, held restore; never opens service."""
        owner = _identifier(owner_id)
        fields = {
            "schema_version",
            "instance_id",
            "owner_id",
            "topic_id",
            "key",
            "purged_at",
            "manifest_sha256",
        }
        if type(manifest) is not dict or set(manifest) != fields:
            raise ValueError("invalid deletion manifest")
        value = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
        if (
            type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or owner != value["owner_id"]
            or acknowledge_restore is not True
            or confirm_topic_id != value["topic_id"]
            or confirm_instance_id != value["instance_id"]
            or _digest(manifest["manifest_sha256"]) != canonical_hash(value)
        ):
            raise ValueError("deletion manifest confirmation mismatch")
        topic = _identifier(value["topic_id"])
        key = request_key(value["key"])
        instance_id = request_key(value["instance_id"])
        when = datetime.fromisoformat(value["purged_at"])
        if when.tzinfo is None:
            raise ValueError("deletion time requires timezone")
        with self._transaction() as conn:
            ChatRepository._owner(conn, owner)
            instance = conn.execute("SELECT instance_id FROM vka_privacy.instance").fetchone()
            if str(instance["instance_id"]) != instance_id:
                raise WorkspaceError("instance_conflict")
            VectorRepository._lock_scope(conn, owner, topic, allow_purged=True)
            conn.execute(
                "INSERT INTO vka_vector.scopes(owner_id,scope_id) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                (owner, topic),
            )
            self._lock(conn, owner, topic)
            existing = self._record(conn, owner, topic)
            if existing:
                if str(existing["request_key"]) != key or existing["purged_at"] != when:
                    raise WorkspaceError("idempotency_conflict")
                return self._receipt(existing)
            if conn.execute(
                "SELECT 1 FROM vka_privacy.topic_purges WHERE owner_id=%s AND request_key=%s",
                (owner, key),
            ).fetchone():
                raise WorkspaceError("idempotency_conflict")
            self._erase(conn, owner, topic)
            row = conn.execute(
                "INSERT INTO vka_privacy.topic_purges "
                "(owner_id,topic_id,request_key,purged_at) "
                "VALUES (%s,%s,%s,%s) RETURNING *",
                (owner, topic, key, when),
            ).fetchone()
            return self._receipt(row)
