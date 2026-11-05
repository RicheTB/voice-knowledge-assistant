-- Explicit exact-URL automation, no search/provider selection or model dispatch.
CREATE SCHEMA vka_research;
CREATE TABLE vka_research.policies (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    revision bigint NOT NULL CHECK(revision>0),
    enabled boolean NOT NULL,
    urls jsonb NOT NULL,
    max_runs integer NOT NULL CHECK(max_runs BETWEEN 0 AND 5),
    per_run_request_limit integer NOT NULL CHECK(per_run_request_limit BETWEEN 0 AND 20),
    total_request_limit integer NOT NULL CHECK(total_request_limit BETWEEN 0 AND 20),
    run_seconds integer NOT NULL CHECK(run_seconds=0 OR run_seconds BETWEEN 30 AND 600),
    expires_at timestamptz,
    started_runs integer NOT NULL DEFAULT 0 CHECK(started_runs BETWEEN 0 AND max_runs),
    allocated_requests integer NOT NULL DEFAULT 0 CHECK(allocated_requests BETWEEN 0 AND total_request_limit),
    PRIMARY KEY(owner_id,scope_id),
    CHECK(enabled=(expires_at IS NOT NULL))
);
CREATE TABLE vka_research.runs (
    run_id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    response_id uuid NOT NULL,
    policy_revision bigint NOT NULL CHECK(policy_revision>0),
    question_sha256 text NOT NULL CHECK(question_sha256 ~ '^[0-9a-f]{64}$'),
    task_id uuid UNIQUE REFERENCES vka_queue.tasks(id),
    reason text CHECK(reason IN ('duplicate_question','budget_exhausted','policy_expired',
      'authorization_required','pending_limit','source_rejected','key_conflict')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(owner_id,scope_id,response_id),
    FOREIGN KEY(owner_id,scope_id) REFERENCES vka_research.policies(owner_id,scope_id),
    CHECK((task_id IS NULL)=(reason IS NOT NULL))
);
CREATE INDEX research_runs_question ON vka_research.runs(owner_id,scope_id,policy_revision,question_sha256)
    WHERE task_id IS NOT NULL;
CREATE INDEX research_runs_recent ON vka_research.runs(owner_id,scope_id,created_at DESC,run_id DESC);
