-- Existing ready generations stay readable, but must be rebuilt before activation.
ALTER TABLE vka_vector.generations DROP CONSTRAINT generations_state_check;
ALTER TABLE vka_vector.generations ADD CONSTRAINT generations_state_check
    CHECK (state IN ('ready', 'active', 'retired'));
ALTER TABLE vka_vector.generations
    ADD COLUMN built_data_revision bigint CHECK (built_data_revision >= 0),
    ADD COLUMN activated_at timestamptz,
    ADD COLUMN retired_at timestamptz,
    ADD COLUMN size_bytes bigint CHECK (size_bytes >= 0),
    ADD CONSTRAINT generations_scope_identity UNIQUE (owner_id, scope_id, generation_id);
CREATE UNIQUE INDEX generations_one_active ON vka_vector.generations(owner_id, scope_id)
    WHERE state = 'active';

CREATE TABLE vka_vector.scopes (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    data_revision bigint NOT NULL DEFAULT 0 CHECK (data_revision >= 0),
    index_revision bigint NOT NULL DEFAULT 0 CHECK (index_revision >= 0),
    active_generation_id uuid,
    PRIMARY KEY (owner_id, scope_id),
    FOREIGN KEY (owner_id, scope_id, active_generation_id)
        REFERENCES vka_vector.generations(owner_id, scope_id, generation_id)
);
INSERT INTO vka_vector.scopes(owner_id, scope_id)
    SELECT owner_id, scope_id FROM vka_vector.sources
    UNION SELECT owner_id, scope_id FROM vka_vector.generations;

CREATE FUNCTION vka_vector.bump_data_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE changed boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        changed := NEW.current_version_id IS NOT NULL OR NEW.deleted;
    ELSIF TG_OP = 'UPDATE' THEN
        changed := NEW.current_version_id IS DISTINCT FROM OLD.current_version_id
                   OR NEW.deleted IS DISTINCT FROM OLD.deleted;
    ELSE
        changed := true;
    END IF;
    IF changed THEN
        INSERT INTO vka_vector.scopes(owner_id, scope_id, data_revision)
        VALUES (COALESCE(NEW.owner_id, OLD.owner_id), COALESCE(NEW.scope_id, OLD.scope_id), 1)
        ON CONFLICT(owner_id, scope_id) DO UPDATE
            SET data_revision = vka_vector.scopes.data_revision + 1;
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER sources_data_revision AFTER INSERT OR UPDATE OR DELETE ON vka_vector.sources
    FOR EACH ROW EXECUTE FUNCTION vka_vector.bump_data_revision();

CREATE TABLE vka_vector.reader_leases (
    lease_token uuid PRIMARY KEY,
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    generation_id uuid NOT NULL,
    profile_id text NOT NULL REFERENCES vka_vector.profiles(profile_id),
    index_revision bigint NOT NULL CHECK (index_revision >= 1),
    data_revision bigint NOT NULL CHECK (data_revision >= 0),
    expires_at timestamptz NOT NULL,
    hard_expires_at timestamptz NOT NULL,
    CHECK (expires_at <= hard_expires_at),
    FOREIGN KEY (owner_id, scope_id, generation_id)
        REFERENCES vka_vector.generations(owner_id, scope_id, generation_id)
);
CREATE INDEX leases_scope_expiry ON vka_vector.reader_leases(owner_id, scope_id, expires_at);
