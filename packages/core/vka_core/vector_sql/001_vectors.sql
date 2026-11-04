-- Facts are independent of the per-generation, derived vector tables.
CREATE TABLE vka_vector.profiles (
    profile_id text PRIMARY KEY,
    model_revision text NOT NULL,
    assets_sha256 text NOT NULL CHECK (assets_sha256 ~ '^[0-9a-f]{64}$'),
    dimension integer NOT NULL CHECK (dimension = 1024),
    preprocessing text NOT NULL
);

CREATE TABLE vka_vector.sources (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    source_id text NOT NULL,
    current_version_id text,
    deleted boolean NOT NULL DEFAULT false,
    PRIMARY KEY (owner_id, scope_id, source_id)
);

CREATE TABLE vka_vector.versions (
    version_id text PRIMARY KEY,
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    source_id text NOT NULL,
    version_sha256 text NOT NULL CHECK (version_sha256 ~ '^[0-9a-f]{64}$'),
    normalized_text text NOT NULL,
    UNIQUE (owner_id, scope_id, source_id, version_id),
    UNIQUE (owner_id, scope_id, source_id, version_sha256),
    FOREIGN KEY (owner_id, scope_id, source_id)
        REFERENCES vka_vector.sources (owner_id, scope_id, source_id)
);

ALTER TABLE vka_vector.sources ADD FOREIGN KEY
    (owner_id, scope_id, source_id, current_version_id)
    REFERENCES vka_vector.versions (owner_id, scope_id, source_id, version_id);

CREATE TABLE vka_vector.chunks (
    chunk_id text PRIMARY KEY,
    version_id text NOT NULL REFERENCES vka_vector.versions (version_id),
    chunker_id text NOT NULL,
    key text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    text text NOT NULL,
    UNIQUE (version_id, chunker_id, key),
    UNIQUE (version_id, chunker_id, ordinal)
);

CREATE TABLE vka_vector.generations (
    generation_id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    profile_id text NOT NULL REFERENCES vka_vector.profiles (profile_id),
    physical_table text NOT NULL UNIQUE,
    state text NOT NULL CHECK (state = 'ready'),
    idempotency_key text NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    chunk_count integer NOT NULL CHECK (chunk_count BETWEEN 1 AND 1000),
    UNIQUE (owner_id, scope_id, idempotency_key),
    CHECK (physical_table = 'g_' || replace(generation_id::text, '-', ''))
);

CREATE INDEX generations_scope ON vka_vector.generations (owner_id, scope_id);
