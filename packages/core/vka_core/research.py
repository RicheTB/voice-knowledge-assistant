"""Deterministic, preauthorised exact-URL gap collection; no search/model IO."""

from contextlib import contextmanager
from uuid import uuid4

from psycopg.types.json import Jsonb

from vka_core.chat_contracts import AnswerError, question_text, validate_evidence_assessment
from vka_core.import_jobs import _hash
from vka_core.queue import _integer
from vka_core.source_fetch import _canonical
from vka_core.source_jobs import SourceJobError, SourceRepository, supplement_spec
from vka_core.vector_store import _generation_id, _identifier


class ResearchError(SourceJobError):
    pass


class _Sources(SourceRepository):
    def __init__(self, dsn, conn):
        super().__init__(dsn)
        self.conn = conn

    @contextmanager
    def _transaction(self):
        yield self.conn


def policy_spec(
    enabled,
    urls,
    max_runs,
    per_run_request_limit,
    total_request_limit,
    run_seconds,
    ttl_seconds,
    partial_answers_enabled=False,
):
    if (
        type(enabled) is not bool
        or type(partial_answers_enabled) is not bool
        or not isinstance(urls, list)
    ):
        raise ValueError("invalid automatic research policy")
    if not enabled:
        if (
            urls
            or any(
                type(v) is not int or v != 0
                for v in (
                    max_runs,
                    per_run_request_limit,
                    total_request_limit,
                    run_seconds,
                    ttl_seconds,
                )
            )
            or partial_answers_enabled
        ):
            raise ValueError("disabled policy cannot authorize collection")
        canonical = []
    else:
        _integer(max_runs, "run limit", maximum=5)
        _integer(per_run_request_limit, "request limit", maximum=20)
        _integer(total_request_limit, "total request limit", maximum=20)
        _integer(run_seconds, "run seconds", minimum=30, maximum=600)
        _integer(ttl_seconds, "policy duration", maximum=86400)
        entries, _ = supplement_spec(
            urls,
            question="policy",
            gap_kind="missing_evidence",
            request_limit=per_run_request_limit,
            run_seconds=run_seconds,
        )
        canonical = sorted(e["url"] for e in entries)
        if per_run_request_limit > total_request_limit:
            raise ValueError("per-run limit exceeds total")
    return dict(
        enabled=enabled,
        urls=canonical,
        max_runs=max_runs,
        per_run_request_limit=per_run_request_limit,
        total_request_limit=total_request_limit,
        run_seconds=run_seconds,
        ttl_seconds=ttl_seconds,
        partial_answers_enabled=partial_answers_enabled,
    )


class ResearchRepository(SourceRepository):
    @staticmethod
    def _research_policy(conn, owner, scope):
        return conn.execute(
            "SELECT *,COALESCE(enabled AND expires_at>clock_timestamp(),false) AS live "
            "FROM vka_research.policies WHERE owner_id=%s AND scope_id=%s FOR UPDATE",
            (owner, scope),
        ).fetchone()

    @staticmethod
    def _public_policy(row):
        keys = (
            "enabled",
            "live",
            "revision",
            "urls",
            "max_runs",
            "per_run_request_limit",
            "total_request_limit",
            "run_seconds",
            "started_runs",
            "allocated_requests",
        )
        value = (
            {k: row[k] for k in keys}
            if row
            else {k: False if k in ("enabled", "live") else [] if k == "urls" else 0 for k in keys}
        )
        value["expires_at"] = row["expires_at"].isoformat() if row and row["expires_at"] else None
        partial_answers_enabled = bool(row and row["partial_answers_enabled"])
        return dict(
            value,
            trigger=(
                "no_candidates_or_partially_answered"
                if partial_answers_enabled
                else "no_candidates"
            ),
            discovery="registered_urls",
            max_rounds=1,
            model_calls=0,
        )

    def get_research_policy(self, owner_id, scope_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            return self._public_policy(self._research_policy(conn, owner, scope))

    def set_research_policy(self, owner_id, scope_id, expected_revision, **spec):
        owner, scope = map(_identifier, (owner_id, scope_id))
        _integer(expected_revision, "expected revision", minimum=0)
        value = policy_spec(**spec)
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            old = self._research_policy(conn, owner, scope)
            if (old["revision"] if old else 0) != expected_revision:
                raise ResearchError("version_conflict")
            if value["enabled"]:
                policy = self._policy(conn, owner, scope)
                self._authorized(policy)
                if any(_canonical(url)[1] not in policy["allowed_hosts"] for url in value["urls"]):
                    raise ResearchError("authorization_required")
            # Policy replacement revokes only the exact tasks attached to this feature.
            source = _Sources(self._dsn, conn)
            for row in conn.execute(
                "SELECT task_id FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s "
                "AND task_id IS NOT NULL ORDER BY task_id",
                (owner, scope),
            ).fetchall():
                source.cancel_source(owner, scope, str(row["task_id"]))
            row = conn.execute(
                "INSERT INTO vka_research.policies(owner_id,scope_id,revision,enabled,urls,"
                "max_runs,per_run_request_limit,total_request_limit,run_seconds,expires_at,"
                "partial_answers_enabled) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN "
                "clock_timestamp()+%s*interval '1 second' ELSE NULL END,%s) "
                "ON CONFLICT(owner_id,scope_id) DO UPDATE SET revision=EXCLUDED.revision,"
                "enabled=EXCLUDED.enabled,urls=EXCLUDED.urls,max_runs=EXCLUDED.max_runs,"
                "per_run_request_limit=EXCLUDED.per_run_request_limit,"
                "total_request_limit=EXCLUDED.total_request_limit,"
                "run_seconds=EXCLUDED.run_seconds,expires_at=EXCLUDED.expires_at,"
                "partial_answers_enabled=EXCLUDED.partial_answers_enabled,"
                "started_runs=0,allocated_requests=0 RETURNING *,enabled AS live",
                (
                    owner,
                    scope,
                    expected_revision + 1,
                    value["enabled"],
                    Jsonb(value["urls"]),
                    value["max_runs"],
                    value["per_run_request_limit"],
                    value["total_request_limit"],
                    value["run_seconds"],
                    value["enabled"],
                    value["ttl_seconds"],
                    value["partial_answers_enabled"],
                ),
            ).fetchone()
            return self._public_policy(row)

    def _run(self, conn, row):
        if row is None:
            return None
        return dict(
            run_id=str(row["run_id"]),
            response_id=str(row["response_id"]),
            policy_revision=row["policy_revision"],
            decision="queued" if row["task_id"] else "stopped",
            reason=row["reason"],
            created_at=row["created_at"].isoformat(),
            collection=_Sources(self._dsn, conn).get_source(
                row["owner_id"], row["scope_id"], str(row["task_id"])
            )
            if row["task_id"]
            else None,
        )

    def runs(self, owner_id, scope_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            rows = conn.execute(
                "SELECT * FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s "
                "ORDER BY created_at DESC,run_id DESC LIMIT 21",
                (owner, scope),
            ).fetchall()
            return dict(runs=[self._run(conn, r) for r in rows[:20]], has_more=len(rows) > 20)

    def response_run(self, owner_id, scope_id, response_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        response = _generation_id(response_id)
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            row = conn.execute(
                "SELECT * FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s "
                "AND response_id=%s",
                (owner, scope, response),
            ).fetchone()
            return dict(run=self._run(conn, row))

    def cancel_run(self, owner_id, scope_id, run_id):
        owner, scope = map(_identifier, (owner_id, scope_id))
        run = _generation_id(run_id)
        with self._transaction() as conn:
            self._scope(conn, owner, scope)
            row = conn.execute(
                "SELECT * FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s AND run_id=%s",
                (owner, scope, run),
            ).fetchone()
            if row is None:
                raise ResearchError("not_found")
            if row["task_id"]:
                _Sources(self._dsn, conn).cancel_source(owner, scope, str(row["task_id"]))
            return dict(run=self._run(conn, row))

    @staticmethod
    def _remaining_gaps(conn, owner, scope, revision, gaps):
        # At most five queued responses per revision. Read their structured gaps,
        # since splitting a display string would lose verbatim question boundaries.
        prior = conn.execute(
            "SELECT c.question,c.result->'unanswered_questions' AS gaps "
            "FROM vka_research.runs r JOIN vka_chat.responses c "
            "ON (c.owner_id,c.topic_id,c.response_id)=(r.owner_id,r.scope_id,r.response_id) "
            "WHERE r.owner_id=%s AND r.scope_id=%s AND r.policy_revision=%s "
            "AND r.task_id IS NOT NULL",
            (owner, scope, revision),
        ).fetchall()
        seen = set()
        for old in prior:
            prior_gaps = old["gaps"] or [old["question"]]
            seen.update(" ".join(item.split()) for item in prior_gaps)
        remaining = []
        for gap in gaps:
            normalized = " ".join(gap.split())
            if normalized not in seen:
                remaining.append(gap)
                seen.add(normalized)
        return remaining

    def can_reanswer(self, conn, owner, scope, conversation, original, question, revision):
        """Admission under the same owner and scope locks as the idempotent chat insert."""
        self._scope(conn, owner, scope)
        run = conn.execute(
            "SELECT r.* FROM vka_research.runs r JOIN vka_chat.responses c "
            "ON c.owner_id=r.owner_id AND c.topic_id=r.scope_id AND c.response_id=r.response_id "
            "WHERE r.owner_id=%s AND r.scope_id=%s AND r.response_id=%s "
            "AND c.conversation_id=%s AND c.state='succeeded' AND c.question=%s "
            "AND r.task_id IS NOT NULL",
            (owner, scope, original, conversation, question),
        ).fetchone()
        if not run or conn.execute(
            "SELECT 1 FROM vka_chat.responses WHERE owner_id=%s AND topic_id=%s "
            "AND conversation_id=%s AND key LIKE %s",
            (owner, scope, conversation, f"research-reanswer:{original}:%"),
        ).fetchone():
            return False
        policy = self._research_policy(conn, owner, scope)
        network = self._policy(conn, owner, scope)
        if (
            not policy
            or not policy["live"]
            or policy["revision"] != run["policy_revision"]
            or network["revision"] != revision
            or not network["live"]
            or any(_canonical(url)[1] not in network["allowed_hosts"] for url in policy["urls"])
        ):
            return False
        job = self._run(conn, run)["collection"]
        return bool(job and job["phase"] == "complete" and job["index"]["result_current"])

    def trigger_connected(self, conn, owner, scope, response_id):
        """Caller owns owner/scope locks and has durably staged a completed answer."""
        row = conn.execute(
            "SELECT * FROM vka_chat.responses WHERE owner_id=%s AND topic_id=%s AND response_id=%s",
            (owner, scope, response_id),
        ).fetchone()
        if not row or row["state"] != "succeeded" or not isinstance(row["result"], dict):
            return
        if row["key"].startswith("research-reanswer:"):
            return
        result = row["result"]
        partial = result.get("status") == "partially_answered"
        if not partial and result.get("evidence_assessment") != {
            "outcome": "no_candidates",
            "provided_count": 0,
        }:
            return
        try:
            validate_evidence_assessment(result, question=row["question"])
        except AnswerError:
            return
        policy = self._research_policy(conn, owner, scope)
        if policy is None or not policy["enabled"]:
            return
        if partial and not policy["partial_answers_enabled"]:
            return
        if conn.execute(
            "SELECT 1 FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s AND response_id=%s",
            (owner, scope, response_id),
        ).fetchone():
            return
        if partial:
            gaps = result["unanswered_questions"]
            remaining = self._remaining_gaps(conn, owner, scope, policy["revision"], gaps)
            question = " ".join(remaining)
        else:
            question = " ".join(question_text(row["question"]).split())
            # A no-candidate query can repeat one gap from an earlier partial
            # supplement. Deduplicate across both trigger types, not just hashes.
            if self._remaining_gaps(conn, owner, scope, policy["revision"], [question]) == []:
                question = ""
        # Hash the submitted supplement text for both triggers. A list-shaped
        # partial identity would differ from the same joined question submitted
        # through the no-candidate trigger, especially after overlap filtering.
        # Collapse whitespace consistently before hashing; keep the actual
        # partial supplement text verbatim for collection.
        digest = _hash(" ".join(question.split()))
        reason, task_id = None, None
        if not policy["live"]:
            reason = "policy_expired"
        elif (
            not question
            or conn.execute(
                "SELECT 1 FROM vka_research.runs WHERE owner_id=%s AND scope_id=%s "
                "AND policy_revision=%s AND question_sha256=%s AND task_id IS NOT NULL LIMIT 1",
                (owner, scope, policy["revision"], digest),
            ).fetchone()
        ):
            reason = "duplicate_question"
        elif (
            policy["started_runs"] >= policy["max_runs"]
            or policy["allocated_requests"] + policy["per_run_request_limit"]
            > policy["total_request_limit"]
        ):
            reason = "budget_exhausted"
        else:
            source = _Sources(self._dsn, conn)
            key = "auto-" + uuid4().hex
            if source.get_source_by_key(owner, scope, key) is not None:
                reason = "key_conflict"
            else:
                try:
                    with conn.transaction():
                        receipt = source.submit_supplement(
                            owner,
                            scope,
                            policy["urls"],
                            key,
                            question=question,
                            gap_kind="missing_evidence",
                            request_limit=policy["per_run_request_limit"],
                            run_seconds=policy["run_seconds"],
                        )
                        task_id = receipt["task_id"]
                        conn.execute(
                            "UPDATE vka_queue.tasks SET deadline_at=LEAST(deadline_at,%s) "
                            "WHERE id=%s",
                            (policy["expires_at"], task_id),
                        )
                        conn.execute(
                            "UPDATE vka_research.policies SET started_runs=started_runs+1,"
                            "allocated_requests=allocated_requests+per_run_request_limit "
                            "WHERE owner_id=%s AND scope_id=%s",
                            (owner, scope),
                        )
                except SourceJobError as exc:
                    task_id = None
                    reason = (
                        exc.code
                        if exc.code in {"pending_limit", "authorization_required"}
                        else "source_rejected"
                    )
        conn.execute(
            "INSERT INTO vka_research.runs(run_id,owner_id,scope_id,response_id,policy_revision,"
            "question_sha256,task_id,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (uuid4(), owner, scope, response_id, policy["revision"], digest, task_id, reason),
        )
