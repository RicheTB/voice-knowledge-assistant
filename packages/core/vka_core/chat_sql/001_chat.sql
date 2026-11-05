-- Independent chat ledger. Apply explicitly after the vector migrations.
CREATE TABLE vka_chat.owner_context (
    owner_id text PRIMARY KEY,
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0)
);

CREATE TABLE vka_chat.conversations (
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    conversation_id uuid NOT NULL,
    title text NOT NULL,
    deleted boolean NOT NULL DEFAULT false,
    next_seq bigint NOT NULL DEFAULT 0 CHECK (next_seq >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, topic_id, conversation_id),
    FOREIGN KEY (owner_id, topic_id) REFERENCES vka_vector.scopes(owner_id, scope_id)
);

CREATE TABLE vka_chat.responses (
    response_id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    conversation_id uuid NOT NULL,
    key text NOT NULL,
    request_hash text NOT NULL,
    question text NOT NULL,
    run_id uuid NOT NULL,
    token uuid,
    state text NOT NULL CHECK (state IN ('running','succeeded','failed','cancelled')),
    result jsonb,
    snapshot jsonb,
    context_revision bigint NOT NULL CHECK (context_revision >= 0),
    error_code text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deadline_at timestamptz NOT NULL DEFAULT (clock_timestamp() + interval '300 seconds'),
    UNIQUE (owner_id, topic_id, conversation_id, key),
    UNIQUE (owner_id, topic_id, conversation_id, response_id),
    FOREIGN KEY (owner_id, topic_id, conversation_id)
        REFERENCES vka_chat.conversations(owner_id, topic_id, conversation_id),
    CHECK ((state = 'running') = (token IS NOT NULL)),
    CHECK ((state = 'succeeded') = (result IS NOT NULL))
);
CREATE UNIQUE INDEX chat_one_running ON vka_chat.responses(owner_id, topic_id, conversation_id)
    WHERE state='running';
CREATE INDEX chat_expiry ON vka_chat.responses(owner_id, deadline_at) WHERE state='running';

CREATE TABLE vka_chat.messages (
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    conversation_id uuid NOT NULL,
    seq bigint NOT NULL CHECK (seq > 0),
    role text NOT NULL CHECK (role IN ('user','assistant')),
    text text NOT NULL,
    response_id uuid NOT NULL,
    PRIMARY KEY (owner_id, topic_id, conversation_id, seq),
    UNIQUE (response_id, role),
    FOREIGN KEY (owner_id, topic_id, conversation_id, response_id)
        REFERENCES vka_chat.responses(owner_id, topic_id, conversation_id, response_id)
);

-- Empty scope_key is reserved for explicitly created profile memory.
-- Versions are immutable audit rows; only the head participates in context.
CREATE TABLE vka_chat.memory_versions (
    owner_id text NOT NULL,
    scope_key text NOT NULL,
    key text NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    value text,
    deleted boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, scope_key, key, version),
    CHECK (deleted = (value IS NULL))
);
CREATE TABLE vka_chat.memory_heads (
    owner_id text NOT NULL,
    scope_key text NOT NULL,
    key text NOT NULL,
    version bigint NOT NULL,
    PRIMARY KEY (owner_id, scope_key, key),
    FOREIGN KEY (owner_id, scope_key, key, version)
        REFERENCES vka_chat.memory_versions(owner_id, scope_key, key, version)
);
