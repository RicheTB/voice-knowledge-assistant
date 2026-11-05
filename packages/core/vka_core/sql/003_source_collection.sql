CREATE SCHEMA vka_source;

ALTER TABLE vka_queue.tasks DROP CONSTRAINT tasks_kind_check;
ALTER TABLE vka_queue.tasks ADD CONSTRAINT tasks_kind_check
    CHECK (kind IN ('noop','txt_import','source_collect'));

CREATE TABLE vka_source.policies (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    revision bigint NOT NULL CHECK (revision>0),
    mode text NOT NULL CHECK (mode IN ('local_only','progressive')),
    allowed_hosts jsonb NOT NULL,
    expires_at timestamptz,
    PRIMARY KEY(owner_id,scope_id),
    CHECK ((mode='progressive') = (expires_at IS NOT NULL))
);

-- Local MVP adapter: bounded original bytes share the PG transaction/backup.
-- Hash identity is separate from source identity and never deduplicated across owners.
CREATE TABLE vka_source.artifacts (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    raw bytea NOT NULL CHECK (octet_length(raw) BETWEEN 1 AND 20971520),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(owner_id,scope_id,sha256)
);

CREATE TABLE vka_source.runs (
    task_id uuid PRIMARY KEY REFERENCES vka_queue.tasks(id),
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    user_key text NOT NULL,
    request_sha256 text NOT NULL,
    base_data_revision bigint NOT NULL,
    base_index_revision bigint NOT NULL,
    policy_revision bigint NOT NULL,
    specifications jsonb NOT NULL,
    network boolean NOT NULL,
    request_count integer NOT NULL DEFAULT 0 CHECK (request_count BETWEEN 0 AND 20),
    result_import_id uuid UNIQUE REFERENCES vka_queue.import_jobs(task_id),
    error_code text,
    UNIQUE(owner_id,scope_id,user_key),
    FOREIGN KEY(owner_id,scope_id) REFERENCES vka_source.policies(owner_id,scope_id)
);

CREATE TABLE vka_source.requests (
    task_id uuid NOT NULL REFERENCES vka_source.runs(task_id),
    sequence integer NOT NULL CHECK (sequence BETWEEN 1 AND 20),
    uri text NOT NULL CHECK (octet_length(uri)<=8192),
    admitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(task_id,sequence)
);

CREATE TABLE vka_source.items (
    task_id uuid NOT NULL REFERENCES vka_source.runs(task_id),
    source_id text NOT NULL,
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    raw_sha256 text NOT NULL,
    media_type text NOT NULL,
    original_uri text NOT NULL,
    resolved_uri text NOT NULL,
    fetched_at timestamptz NOT NULL,
    title text NOT NULL,
    page_count integer,
    parser_version text NOT NULL,
    version_sha256 text NOT NULL,
    extracted_text text,
    PRIMARY KEY(task_id,source_id),
    FOREIGN KEY(owner_id,scope_id,raw_sha256)
        REFERENCES vka_source.artifacts(owner_id,scope_id,sha256)
);

CREATE FUNCTION vka_source.protect_completion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind='source_collect' AND NEW.state='succeeded' AND NOT EXISTS (
        SELECT 1 FROM vka_source.runs r JOIN vka_queue.import_jobs j
          ON j.task_id=r.result_import_id AND j.owner_id=r.owner_id AND j.scope_id=r.scope_id
        WHERE r.task_id=NEW.id
    ) THEN
        RAISE EXCEPTION 'collection index task is not recorded';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER protect_source_completion BEFORE UPDATE ON vka_queue.tasks
    FOR EACH ROW EXECUTE FUNCTION vka_source.protect_completion();

CREATE FUNCTION vka_source.clear_transient_text() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind='source_collect' AND NEW.state IN ('succeeded','cancelled','failed') THEN
        UPDATE vka_source.items SET extracted_text=NULL WHERE task_id=NEW.id;
        UPDATE vka_source.runs SET error_code=CASE
            WHEN NEW.state='succeeded' THEN NULL
            WHEN NEW.state='cancelled' THEN 'cancelled'
            ELSE COALESCE(error_code,'lease_expired') END WHERE task_id=NEW.id;
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER clear_source_text AFTER UPDATE ON vka_queue.tasks
    FOR EACH ROW EXECUTE FUNCTION vka_source.clear_transient_text();
