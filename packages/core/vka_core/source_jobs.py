"""Durable bounded source collection; raw artifacts and index handoff are atomic.

The local PG artifact adapter deliberately shares transaction/backup boundaries.
No method executes network IO, parsing or model inference inside a transaction.
"""

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

from psycopg.types.json import Jsonb

from vka_core.import_jobs import ImportRepository, _hash, documents_from_bytes
from vka_core.index_lifecycle import IndexRepository
from vka_core.queue import QueueError, QueueRepository, _integer
from vka_core.source_fetch import FetchError, _canonical, _host
from vka_core.source_supervisor import MAX_INPUT, MEDIA, SourceProcessError, _result
from vka_core.vector_store import _digest, _generation_id, _identifier

MAX_TOPIC_RAW = 200 * 1024**2
FAILURES = {
    "invalid_source",
    "unsupported_media",
    "no_text",
    "encrypted_pdf",
    "page_limit",
    "content_limit",
    "parse_failed",
    "invalid_url",
    "host_denied",
    "address_denied",
    "redirect_limit",
    "attempt_limit",
    "byte_limit",
    "timeout",
    "fetch_failed",
    "resource_limit",
    "monitor_failed",
    "snapshot_stale",
    "authorization_required",
}
_JOIN = "SELECT t.*,r.* FROM vka_queue.tasks t JOIN vka_source.runs r ON r.task_id=t.id "


class SourceJobError(QueueError):
    def __init__(self, code="operation_failed"):
        self.code = code
        super().__init__(code)


class _BoundImport(ImportRepository):
    def __init__(self, dsn, connection):
        super().__init__(dsn)
        self.connection = connection

    @contextmanager
    def _transaction(self):
        yield self.connection


def _hosts(values):
    if not isinstance(values, list) or not 1 <= len(values) <= 20:
        raise ValueError("invalid allowed hosts")
    try:
        canonical = sorted({_host(v) for v in values})
    except FetchError:
        raise ValueError("invalid allowed hosts") from None
    if len(canonical) != len(values):
        raise ValueError("duplicate allowed host")
    return canonical


def _urls(entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= 5:
        raise ValueError("invalid source batch")
    result, sources = [], set()
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"source_id", "url"}:
            raise ValueError("invalid source entry")
        source = _identifier(item["source_id"])
        if source in sources:
            raise ValueError("duplicate source")
        sources.add(source)
        try:
            url, _, _ = _canonical(item["url"])
        except FetchError:
            raise SourceJobError("invalid_url") from None
        result.append(dict(kind="url", source_id=source, url=url))
    return sorted(result, key=lambda d: d["source_id"])


def supplement_question(question):
    """Normalize a question under the manual supplement input limits."""
    if (
        not isinstance(question, str)
        or not 1 <= len(question.strip()) <= 2000
        or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in question)
    ):
        raise ValueError("invalid supplement question")
    question = question.strip()
    if len(question.encode("utf-8")) > 8192:
        raise ValueError("invalid supplement question")
    return question


def supplement_spec(urls, *, question, gap_kind, request_limit, run_seconds):
    """Validate a user-specified gap; this never discovers URLs or infers consent."""
    question = supplement_question(question)
    if gap_kind not in ("missing_evidence", "stale_evidence", "conflicting_evidence"):
        raise ValueError("invalid gap kind")
    _integer(request_limit, "request limit", maximum=20)
    _integer(run_seconds, "run seconds", minimum=30, maximum=600)
    if not isinstance(urls, list) or not 1 <= len(urls) <= min(5, request_limit):
        raise ValueError("invalid supplement urls")
    entries = []
    for url in urls:
        if not isinstance(url, str) or len(url) > 2048:
            raise ValueError("invalid supplement url")
        try:
            canonical, _, _ = _canonical(url)
        except FetchError:
            raise ValueError("invalid supplement url") from None
        entries.append(
            dict(source_id="web-" + hashlib.sha256(canonical.encode()).hexdigest(), url=canonical)
        )
    spec = _urls(entries)
    return spec, dict(
        question=question, gap_kind=gap_kind, request_limit=request_limit, run_seconds=run_seconds
    )


class SourceRepository(QueueRepository):
    def migrate(self):
        ImportRepository(self._dsn).migrate()

    @staticmethod
    def _scope(conn, owner, scope):
        IndexRepository._lock_scope(conn, owner, scope)
        if not conn.execute(
            "SELECT 1 FROM vka_vector.scopes WHERE owner_id=%s AND scope_id=%s",
            (owner, scope),
        ).fetchone():
            raise SourceJobError("not_found")

    @staticmethod
    def _policy(conn, owner, scope):
        conn.execute(
            "INSERT INTO vka_source.policies(owner_id,scope_id,revision,mode,allowed_hosts) "
            "VALUES (%s,%s,1,'local_only','[]') ON CONFLICT DO NOTHING",
            (owner, scope),
        )
        return conn.execute(
            "SELECT *,expires_at>clock_timestamp() AS live FROM vka_source.policies "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, scope),
        ).fetchone()

    @staticmethod
    def _policy_public(row):
        return dict(
            mode=row["mode"],
            allowed_hosts=row["allowed_hosts"],
            revision=row["revision"],
            expires_at=row["expires_at"].isoformat() if row["expires_at"] else None,
            network_authorized=bool(row["live"]),
            max_sources=5,
            max_requests=20,
            run_seconds=600,
            search_provider="not_configured",
        )

    def get_policy(self, owner_id, scope_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            return self._policy_public(self._policy(conn, owner, scope))

    def set_policy(self, owner_id, scope_id, *, mode, allowed_hosts, ttl_seconds):
        owner, scope = map(_identifier, (owner_id, scope_id))
        if mode not in ("local_only", "progressive"):
            raise ValueError("invalid collection mode")
        if mode == "local_only":
            if allowed_hosts != [] or type(ttl_seconds) is not int or ttl_seconds != 0:
                raise ValueError("local policy cannot authorize network")
            hosts = []
        else:
            hosts = _hosts(allowed_hosts)
            _integer(ttl_seconds, "policy duration", maximum=86400)
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            self._policy(conn, owner, scope)
            conn.execute(
                "UPDATE vka_source.policies SET revision=revision+1,mode=%s,allowed_hosts=%s,"
                "expires_at=CASE WHEN %s>0 THEN clock_timestamp()+%s*interval '1 second' "
                "ELSE NULL END WHERE owner_id=%s AND scope_id=%s",
                (mode, Jsonb(hosts), ttl_seconds, ttl_seconds, owner, scope),
            )
            return self._policy_public(self._policy(conn, owner, scope))

    @staticmethod
    def _artifact(conn, owner, scope, raw):
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_INPUT:
            raise SourceJobError("invalid_source")
        digest = hashlib.sha256(raw).hexdigest()
        old = conn.execute(
            "SELECT octet_length(raw) AS size FROM vka_source.artifacts "
            "WHERE owner_id=%s AND scope_id=%s AND sha256=%s",
            (owner, scope, digest),
        ).fetchone()
        if old:
            if old["size"] != len(raw):
                raise SourceJobError("invalid_source")
            return digest
        used = conn.execute(
            "SELECT COALESCE(sum(octet_length(raw)),0) AS n FROM vka_source.artifacts "
            "WHERE owner_id=%s AND scope_id=%s",
            (owner, scope),
        ).fetchone()["n"]
        if used + len(raw) > MAX_TOPIC_RAW:
            raise SourceJobError("content_limit")
        conn.execute(
            "INSERT INTO vka_source.artifacts(owner_id,scope_id,sha256,raw) VALUES (%s,%s,%s,%s)",
            (owner, scope, digest, raw),
        )
        return digest

    def submit_upload(self, owner_id, scope_id, source_id, raw, media_type, key):
        owner, scope, source, key = map(_identifier, (owner_id, scope_id, source_id, key))
        if not isinstance(media_type, str) or media_type not in MEDIA:
            raise SourceJobError("unsupported_media")
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_INPUT:
            raise SourceJobError("invalid_source")
        spec = [
            dict(
                kind="upload",
                source_id=source,
                media_type=media_type,
                raw_sha256=hashlib.sha256(raw).hexdigest(),
            )
        ]
        return self._submit(owner, scope, spec, key, raw)

    def submit_urls(self, owner_id, scope_id, entries, key):
        owner, scope, key = map(_identifier, (owner_id, scope_id, key))
        return self._submit(owner, scope, _urls(entries), key, None)

    def submit_supplement(self, owner_id, scope_id, urls, key, **limits):
        owner, scope, key = map(_identifier, (owner_id, scope_id, key))
        spec, supplement = supplement_spec(urls, **limits)
        return self._submit(owner, scope, spec, key, None, supplement=supplement)

    def _submit(self, owner, scope, specifications, key, raw, *, supplement=None):
        # Preserve ordinary DEV014 idempotency fingerprints across upgrades.
        fingerprint = _hash(specifications if supplement is None else [specifications, supplement])
        seconds = supplement["run_seconds"] if supplement else 600
        network = raw is None
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            existing = conn.execute(
                _JOIN + "WHERE r.owner_id=%s AND r.scope_id=%s AND r.user_key=%s",
                (owner, scope, key),
            ).fetchone()
            if existing:
                if existing["request_sha256"] != fingerprint:
                    raise SourceJobError("idempotency_conflict")
                return self._public(conn, existing)
            policy = self._policy(conn, owner, scope)
            if network:
                self._authorized(policy)
                if any(
                    _canonical(s["url"])[1] not in policy["allowed_hosts"] for s in specifications
                ):
                    raise SourceJobError("host_denied")
            for spec in specifications:
                if conn.execute(
                    "SELECT 1 FROM vka_vector.sources WHERE owner_id=%s AND scope_id=%s "
                    "AND source_id=%s AND deleted",
                    (owner, scope, spec["source_id"]),
                ).fetchone():
                    raise SourceJobError("snapshot_stale")
            pending = conn.execute(
                "SELECT count(*) AS n FROM vka_source.runs r JOIN vka_queue.tasks t "
                "ON t.id=r.task_id WHERE r.owner_id=%s AND r.scope_id=%s "
                "AND t.state IN ('queued','running')",
                (owner, scope),
            ).fetchone()["n"]
            if pending >= 4:
                raise SourceJobError("pending_limit")
            if raw is not None:
                self._artifact(conn, owner, scope, raw)
            data, index = ImportRepository._versions(conn, owner, scope)
            task = conn.execute(
                "INSERT INTO vka_queue.tasks(id,key,kind,state,max_attempts,deadline_seconds,"
                "deadline_at) VALUES (%s,%s,'source_collect','queued',1,%s,"
                "clock_timestamp()+%s*interval '1 second') RETURNING *",
                (uuid4(), "source:" + _hash([owner, scope, key]), seconds, seconds),
            ).fetchone()
            conn.execute(
                "INSERT INTO vka_source.runs(task_id,owner_id,scope_id,user_key,request_sha256,"
                "base_data_revision,base_index_revision,policy_revision,specifications,network,"
                "supplement) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    task["id"],
                    owner,
                    scope,
                    key,
                    fingerprint,
                    data,
                    index,
                    policy["revision"],
                    Jsonb(specifications),
                    network,
                    Jsonb(supplement) if supplement else None,
                ),
            )
            self._event(conn, task)
            return self._public(
                conn, conn.execute(_JOIN + "WHERE t.id=%s", (task["id"],)).fetchone()
            )

    @staticmethod
    def _authorized(policy):
        if policy["mode"] != "progressive" or not policy["live"]:
            raise SourceJobError("authorization_required")

    def _guard(self, conn, row):
        if ImportRepository._versions(conn, row["owner_id"], row["scope_id"]) != (
            row["base_data_revision"],
            row["base_index_revision"],
        ):
            raise SourceJobError("snapshot_stale")
        policy = self._policy(conn, row["owner_id"], row["scope_id"])
        if policy["revision"] != row["policy_revision"]:
            raise SourceJobError("authorization_required")
        if row["network"]:
            self._authorized(policy)
        return policy

    def _locked(self, conn, task_id, token):
        task_id, token = _generation_id(task_id), _generation_id(token)
        context = conn.execute(
            "SELECT owner_id,scope_id FROM vka_source.runs WHERE task_id=%s",
            (task_id,),
        ).fetchone()
        if not context:
            raise SourceJobError("lease_lost")
        IndexRepository._lock_scope(conn, context["owner_id"], context["scope_id"])
        row = conn.execute(_JOIN + "WHERE t.id=%s FOR UPDATE OF t,r", (task_id,)).fetchone()
        if not ImportRepository._live(conn, row, token):
            raise SourceJobError("lease_lost")
        return row

    @staticmethod
    def _final_guard(conn, row, token, stop=None, *, authorization=True):
        if stop is not None and stop.is_set():
            raise SourceJobError("stopped")
        if not ImportRepository._live(conn, row, _generation_id(token)):
            raise SourceJobError("lease_lost")
        if authorization:
            valid = conn.execute(
                "SELECT revision=%s AND (NOT %s OR "
                "(mode='progressive' AND expires_at>clock_timestamp())) "
                "AND clock_timestamp()<%s AND clock_timestamp()<%s AS valid "
                "FROM vka_source.policies WHERE owner_id=%s AND scope_id=%s",
                (
                    row["policy_revision"],
                    row["network"],
                    row["lease_expires_at"],
                    row["deadline_at"],
                    row["owner_id"],
                    row["scope_id"],
                ),
            ).fetchone()
            if not valid or not valid["valid"]:
                raise SourceJobError("authorization_required")
        if stop is not None and stop.is_set():
            raise SourceJobError("stopped")

    def claim_source(self, worker_id):
        return self.claim(worker_id, 30, kind="source_collect")

    def recover_sources(self):
        return self.recover_expired(kind="source_collect")

    def payload(self, task_id, token):
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            policy = self._guard(conn, row)
            entries = []
            for item in row["specifications"]:
                item = dict(item)
                # Parse results are durable on the run record, but are not
                # part of the worker's original input contract.
                item.pop("_source_result", None)
                if item["kind"] == "upload":
                    artifact = conn.execute(
                        "SELECT raw FROM vka_source.artifacts WHERE owner_id=%s AND scope_id=%s "
                        "AND sha256=%s",
                        (row["owner_id"], row["scope_id"], item["raw_sha256"]),
                    ).fetchone()
                    if (
                        not artifact
                        or hashlib.sha256(artifact["raw"]).hexdigest() != item["raw_sha256"]
                    ):
                        raise SourceJobError("invalid_source")
                    item["raw"] = bytes(artifact["raw"])
                entries.append(item)
            self._final_guard(conn, row, token)
            remaining = conn.execute(
                "SELECT extract(epoch FROM (%s-clock_timestamp())) AS seconds",
                (row["deadline_at"],),
            ).fetchone()["seconds"]
            return dict(
                entries=entries,
                allowed_hosts=policy["allowed_hosts"],
                remaining_seconds=float(remaining),
            )

    def heartbeat(self, task_id, token):
        try:
            with self._transaction() as conn:
                row = self._locked(conn, task_id, token)
                try:
                    self._guard(conn, row)
                except SourceJobError as exc:
                    self._terminal(conn, row, "failed", exc.code)
                    self._final_guard(conn, row, token, authorization=False)
                    return False
                renewed = conn.execute(
                    "UPDATE vka_queue.tasks SET "
                    "lease_expires_at=clock_timestamp()+interval '30 seconds',"
                    "updated_at=clock_timestamp() WHERE id=%s "
                    "AND lease_expires_at>clock_timestamp() "
                    "AND deadline_at>clock_timestamp() RETURNING id",
                    (row["id"],),
                ).fetchone()
                # Retain original lease for commit-boundary fencing.
                self._final_guard(conn, row, token)
                return renewed is not None
        except SourceJobError as exc:
            if exc.code in {"lease_lost", "snapshot_stale", "authorization_required"}:
                return False
            raise

    def admit_request(self, task_id, token, uri, *, stop=None):
        try:
            canonical, host, _ = _canonical(uri)
        except FetchError:
            raise SourceJobError("invalid_url") from None
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            policy = self._guard(conn, row)
            if not row["network"]:
                raise SourceJobError("authorization_required")
            if host not in policy["allowed_hosts"]:
                raise SourceJobError("host_denied")
            limit = row["supplement"]["request_limit"] if row["supplement"] else 20
            if row["request_count"] >= limit:
                raise SourceJobError("attempt_limit")
            conn.execute(
                "INSERT INTO vka_source.requests(task_id,sequence,uri) VALUES (%s,%s,%s)",
                (row["id"], row["request_count"] + 1, canonical),
            )
            conn.execute(
                "UPDATE vka_source.runs SET request_count=request_count+1 WHERE task_id=%s",
                (row["id"],),
            )
            self._guard(conn, row)
            self._final_guard(conn, row, token, stop)
            return True

    def store_result(
        self,
        task_id,
        token,
        source_id,
        raw,
        extraction,
        *,
        original_uri,
        resolved_uri,
        fetched_at,
        stop=None,
    ):
        source = _identifier(source_id)
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_INPUT:
            raise SourceJobError("invalid_source")
        try:
            media = extraction["media_type"]
            if media not in MEDIA:
                raise ValueError()
            extraction = _result(json.dumps(extraction).encode(), 0, media)
            when = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValueError()
        except (ValueError, TypeError, KeyError, AttributeError, SourceProcessError):
            raise SourceJobError("invalid_source") from None
        # Match the established index normal form *before* recording its hash.
        # HTML entities can yield a leading U+FEFF even though raw UTF-8 had no BOM.
        # Original bytes and parser metadata stay separate and unchanged.
        try:
            normalized = documents_from_bytes(
                [dict(source_id=source, raw=extraction["text"].encode())]
            )[0]
        except ValueError:
            raise SourceJobError("content_limit") from None
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            policy = self._guard(conn, row)
            spec = next((s for s in row["specifications"] if s["source_id"] == source), None)
            if not spec:
                raise SourceJobError("invalid_source")
            if spec["kind"] == "upload":
                if (
                    original_uri != "upload:" + source
                    or resolved_uri != original_uri
                    or spec["media_type"] != media
                    or hashlib.sha256(raw).hexdigest() != spec["raw_sha256"]
                ):
                    raise SourceJobError("invalid_source")
            else:
                try:
                    original, _, _ = _canonical(original_uri)
                    resolved, host, _ = _canonical(resolved_uri)
                except FetchError:
                    raise SourceJobError("invalid_url") from None
                if original != spec["url"] or host not in policy["allowed_hosts"]:
                    raise SourceJobError("host_denied")
                if not conn.execute(
                    "SELECT 1 FROM vka_source.requests WHERE task_id=%s AND uri=%s",
                    (row["id"], resolved),
                ).fetchone():
                    raise SourceJobError("invalid_source")
                original_uri, resolved_uri = original, resolved
            digest = self._artifact(conn, row["owner_id"], row["scope_id"], raw)
            version = normalized["version_sha256"]
            specifications = [
                {
                    **item,
                    "_source_result": {"page_ranges": extraction["page_ranges"]},
                }
                if item["source_id"] == source
                else item
                for item in row["specifications"]
            ]
            conn.execute(
                "INSERT INTO vka_source.items(task_id,source_id,owner_id,scope_id,raw_sha256,"
                "media_type,original_uri,resolved_uri,fetched_at,title,page_count,parser_version,"
                "version_sha256,extracted_text) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    row["id"],
                    source,
                    row["owner_id"],
                    row["scope_id"],
                    digest,
                    media,
                    original_uri,
                    resolved_uri,
                    when,
                    extraction["title"],
                    extraction["page_count"],
                    extraction["parser_version"],
                    version,
                    normalized["normalized_text"],
                ),
            )
            conn.execute(
                "UPDATE vka_source.runs SET specifications=%s WHERE task_id=%s",
                (Jsonb(specifications), row["id"]),
            )
            self._guard(conn, row)
            self._final_guard(conn, row, token, stop)

    def _terminal(self, conn, row, state, code=None):
        if code:
            conn.execute(
                "UPDATE vka_source.runs SET error_code=%s WHERE task_id=%s", (code, row["id"])
            )
        changed = conn.execute(
            "UPDATE vka_queue.tasks SET state=%s,lease_token=NULL,lease_expires_at=NULL,"
            "worker_id=NULL,updated_at=clock_timestamp() WHERE id=%s RETURNING *",
            (state, row["id"]),
        ).fetchone()
        self._event(conn, changed)

    def fail_source(self, task_id, token, code):
        if not isinstance(code, str) or code not in FAILURES:
            raise ValueError("invalid source failure")
        try:
            with self._transaction() as conn:
                row = self._locked(conn, task_id, token)
                self._terminal(conn, row, "failed", code)
                self._final_guard(conn, row, token, authorization=False)
                return True
        except SourceJobError as exc:
            if exc.code == "lease_lost":
                return False
            raise

    def prepare_index(self, task_id, token, *, stop=None):
        with self._transaction() as conn:
            row = self._locked(conn, task_id, token)
            self._guard(conn, row)
            self._final_guard(conn, row, token, stop)
            items = conn.execute(
                "SELECT * FROM vka_source.items WHERE task_id=%s", (row["id"],)
            ).fetchall()
            if {i["source_id"] for i in items} != {s["source_id"] for s in row["specifications"]}:
                raise SourceJobError("invalid_source")
            current = conn.execute(
                "SELECT s.source_id,v.normalized_text,v.version_sha256 FROM vka_vector.sources s "
                "JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
                "WHERE s.owner_id=%s AND s.scope_id=%s AND NOT s.deleted",
                (row["owner_id"], row["scope_id"]),
            ).fetchall()
            current_hashes = {i["source_id"]: i["version_sha256"] for i in current}
            if row["supplement"] and all(
                current_hashes.get(i["source_id"]) == i["version_sha256"] for i in items
            ):
                conn.execute(
                    "UPDATE vka_source.runs SET no_new_information=true WHERE task_id=%s",
                    (row["id"],),
                )
                self._terminal(conn, row, "succeeded")
                receipt = self._public(
                    conn, conn.execute(_JOIN + "WHERE t.id=%s", (row["id"],)).fetchone()
                )
                self._guard(conn, row)
                self._final_guard(conn, row, token, stop)
                return receipt
            merged = {i["source_id"]: i["normalized_text"] for i in current}
            merged.update({i["source_id"]: i["extracted_text"] for i in items})
            try:
                documents = documents_from_bytes(
                    [dict(source_id=source, raw=text.encode()) for source, text in merged.items()]
                )
            except (ValueError, AttributeError):
                raise SourceJobError("content_limit") from None
            index = _BoundImport(self._dsn, conn).submit(
                row["owner_id"],
                row["scope_id"],
                documents,
                "source-" + str(row["id"]),
            )
            conn.execute(
                "UPDATE vka_source.runs SET result_import_id=%s WHERE task_id=%s",
                (index["task_id"], row["id"]),
            )
            conn.execute(
                "UPDATE vka_queue.tasks SET deadline_at=LEAST(deadline_at,%s), "
                "max_attempts=CASE WHEN %s THEN 1 ELSE max_attempts END WHERE id=%s",
                (row["deadline_at"], row["supplement"] is not None, index["task_id"]),
            )
            self._terminal(conn, row, "succeeded")
            receipt = self._public(
                conn, conn.execute(_JOIN + "WHERE t.id=%s", (row["id"],)).fetchone()
            )
            self._guard(conn, row)
            self._final_guard(conn, row, token, stop)
            return receipt

    def _public(self, conn, row):
        if not row:
            return None
        child = (
            _BoundImport(self._dsn, conn).get_import(
                row["owner_id"], row["scope_id"], row["result_import_id"]
            )
            if row["result_import_id"]
            else None
        )
        phase = row["state"]
        if row["no_new_information"]:
            current = ImportRepository._versions(conn, row["owner_id"], row["scope_id"]) == (
                row["base_data_revision"],
                row["base_index_revision"],
            )
            phase = "no_new_information" if current else "index_stale"
        if child:
            phase = (
                ("complete" if child["result_current"] else "index_stale")
                if child["state"] == "succeeded"
                else "index_" + child["state"]
            )
        result = dict(
            task_id=str(row["id"]),
            state=row["state"],
            phase=phase,
            request_count=row["request_count"],
            error_code=row["error_code"],
            source_ids=[s["source_id"] for s in row["specifications"]],
            index=child,
        )
        if row["supplement"]:
            result["supplement"] = row["supplement"]
        return result

    def get_source(self, owner_id, scope_id, task_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            return self._public(
                conn,
                conn.execute(
                    _JOIN + "WHERE r.owner_id=%s AND r.scope_id=%s AND t.id=%s",
                    (owner, scope, _generation_id(task_id)),
                ).fetchone(),
            )

    def get_source_by_key(self, owner_id, scope_id, key):
        owner, scope, key = map(_identifier, (owner_id, scope_id, key))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            return self._public(
                conn,
                conn.execute(
                    _JOIN + "WHERE r.owner_id=%s AND r.scope_id=%s AND r.user_key=%s",
                    (owner, scope, key),
                ).fetchone(),
            )

    def cancel_source(self, owner_id, scope_id, task_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            row = conn.execute(
                _JOIN + "WHERE r.owner_id=%s AND r.scope_id=%s AND t.id=%s FOR UPDATE OF t,r",
                (owner, scope, _generation_id(task_id)),
            ).fetchone()
            if not row:
                return False
            if row["result_import_id"]:
                return _BoundImport(self._dsn, conn).cancel_import(
                    owner, scope, row["result_import_id"]
                )
            if row["state"] == "cancelled":
                return True
            if row["state"] not in {"queued", "running"}:
                return False
            self._terminal(conn, row, "cancelled")
            return True

    def provenance(self, owner_id, scope_id, source_id, version_sha256):
        owner, scope, source = map(_identifier, (owner_id, scope_id, source_id))
        version = _digest(version_sha256)
        with self._transaction() as conn:
            IndexRepository._lock_scope(conn, owner, scope)
            return conn.execute(
                "SELECT i.raw_sha256,octet_length(a.raw) AS raw_size,i.media_type,"
                "i.original_uri,i.resolved_uri,i.fetched_at,i.title,i.page_count,i.parser_version,"
                "i.version_sha256 FROM vka_source.items i "
                "JOIN vka_source.runs r ON r.task_id=i.task_id "
                "JOIN vka_queue.tasks t ON t.id=r.result_import_id AND t.state='succeeded' "
                "JOIN vka_source.artifacts a ON (a.owner_id,a.scope_id,a.sha256)="
                "(i.owner_id,i.scope_id,i.raw_sha256) "
                "JOIN vka_vector.sources s ON (s.owner_id,s.scope_id,s.source_id)="
                "(i.owner_id,i.scope_id,i.source_id) AND NOT s.deleted "
                "JOIN vka_vector.versions v ON v.version_id=s.current_version_id "
                "AND v.version_sha256=i.version_sha256 "
                "WHERE i.owner_id=%s AND i.scope_id=%s AND i.source_id=%s "
                "AND i.version_sha256=%s ORDER BY t.updated_at DESC,t.id DESC LIMIT 1",
                (owner, scope, source, version),
            ).fetchone()
