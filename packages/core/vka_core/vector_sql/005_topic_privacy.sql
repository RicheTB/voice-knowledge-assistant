-- A cleared topic ID is permanently closed. Content and financial facts differ.
ALTER TABLE vka_vector.scopes ADD COLUMN privacy_purged boolean NOT NULL DEFAULT false;
CREATE SCHEMA vka_privacy;
CREATE TABLE vka_privacy.instance (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    instance_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid()
);
INSERT INTO vka_privacy.instance(singleton) VALUES (true);
CREATE TABLE vka_privacy.topic_purges (
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    request_key uuid NOT NULL,
    purged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(owner_id,topic_id),
    UNIQUE(owner_id,request_key),
    FOREIGN KEY(owner_id,topic_id) REFERENCES vka_vector.scopes(owner_id,scope_id)
);
