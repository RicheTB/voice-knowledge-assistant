-- Explicit relation annotations are materialized for each immutable index generation.
-- Explicit migration backfills current generations; stale generations remain unreadable.
ALTER TABLE vka_vector.generations
    ADD COLUMN relations_ready boolean NOT NULL DEFAULT false;

CREATE TABLE vka_vector.relation_facts (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    generation_id uuid NOT NULL,
    source_id text NOT NULL,
    version_sha256 text NOT NULL CHECK (version_sha256 ~ '^[0-9a-f]{64}$'),
    chunk_id text NOT NULL REFERENCES vka_vector.chunks(chunk_id),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    subject text NOT NULL CHECK (char_length(subject) BETWEEN 1 AND 64),
    predicate text NOT NULL CHECK (char_length(predicate) BETWEEN 1 AND 32),
    object text NOT NULL CHECK (char_length(object) BETWEEN 1 AND 64),
    quote text NOT NULL CHECK (char_length(quote) BETWEEN 1 AND 200),
    PRIMARY KEY (generation_id, source_id, version_sha256, start_offset, end_offset),
    FOREIGN KEY (owner_id, scope_id, generation_id)
        REFERENCES vka_vector.generations(owner_id, scope_id, generation_id) ON DELETE CASCADE
);

CREATE INDEX relation_facts_subject
    ON vka_vector.relation_facts(owner_id, scope_id, generation_id, subject, source_id, start_offset, chunk_id);
CREATE INDEX relation_facts_object
    ON vka_vector.relation_facts(owner_id, scope_id, generation_id, object, source_id, start_offset, chunk_id);
