ALTER TABLE vka_queue.tasks DROP CONSTRAINT tasks_kind_check;
ALTER TABLE vka_queue.tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN ('noop','txt_import'));
CREATE TABLE vka_queue.import_jobs (
    task_id uuid PRIMARY KEY REFERENCES vka_queue.tasks(id),
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    user_key text NOT NULL,
    request_sha256 text NOT NULL,
    profile_id text NOT NULL,
    base_data_revision bigint NOT NULL CHECK (base_data_revision>=0),
    base_index_revision bigint NOT NULL CHECK (base_index_revision>=0),
    input_metadata jsonb NOT NULL,
    payload jsonb,
    result_generation_id uuid,
    result_index_revision bigint,
    error_code text,
    UNIQUE(owner_id,scope_id,user_key)
);

-- Does not authorize old binaries to run; it prevents an old noop complete SQL
-- from reporting a successful import without publishing this task's index.
CREATE FUNCTION vka_queue.protect_import_completion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind IS DISTINCT FROM OLD.kind THEN
        RAISE EXCEPTION 'task kind is immutable';
    END IF;
    IF NEW.kind='txt_import' AND NEW.state='succeeded' THEN
        IF NOT EXISTS (
            SELECT 1 FROM vka_queue.import_jobs j
            JOIN vka_vector.generations g ON g.generation_id=j.result_generation_id
              AND g.owner_id=j.owner_id AND g.scope_id=j.scope_id AND g.profile_id=j.profile_id
            JOIN vka_vector.scopes s ON s.owner_id=j.owner_id AND s.scope_id=j.scope_id
            WHERE j.task_id=NEW.id AND g.idempotency_key='import:'||NEW.id::text
              AND g.state='active' AND s.active_generation_id=g.generation_id
              AND s.index_revision=j.result_index_revision
        ) THEN
            RAISE EXCEPTION 'import result is not published';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER protect_import_completion BEFORE UPDATE ON vka_queue.tasks
    FOR EACH ROW EXECUTE FUNCTION vka_queue.protect_import_completion();

CREATE FUNCTION vka_queue.clear_import_payload() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind='txt_import' AND NEW.state IN ('succeeded','cancelled','failed') THEN
        UPDATE vka_queue.import_jobs SET payload=NULL, error_code=CASE
            WHEN NEW.state='succeeded' THEN NULL
            WHEN NEW.state='cancelled' THEN 'cancelled'
            ELSE COALESCE(error_code,'retry_exhausted') END WHERE task_id=NEW.id;
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER clear_import_payload AFTER UPDATE ON vka_queue.tasks
    FOR EACH ROW EXECUTE FUNCTION vka_queue.clear_import_payload();
