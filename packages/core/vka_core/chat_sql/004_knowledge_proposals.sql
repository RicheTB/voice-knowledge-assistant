-- Human-reviewed, topic-scoped candidates copied from current explicit relations.
-- Proposals are separate from explicit memories and are never prompt context.
CREATE TABLE vka_chat.knowledge_proposals (
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    proposal_id uuid NOT NULL,
    generation_id uuid NOT NULL,
    source_id text NOT NULL,
    version_sha256 text NOT NULL CHECK (version_sha256 ~ '^[0-9a-f]{64}$'),
    chunk_id text NOT NULL CHECK (chunk_id ~ '^[0-9a-f]{64}$'),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    subject text NOT NULL CHECK (char_length(subject) BETWEEN 1 AND 64),
    predicate text NOT NULL CHECK (char_length(predicate) BETWEEN 1 AND 32),
    object text NOT NULL CHECK (char_length(object) BETWEEN 1 AND 64),
    quote text NOT NULL CHECK (char_length(quote) BETWEEN 1 AND 200),
    valid_from timestamptz,
    valid_until timestamptz,
    status text NOT NULL CHECK (status IN ('pending','accepted','rejected')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reviewed_at timestamptz,
    PRIMARY KEY (owner_id, topic_id, proposal_id),
    UNIQUE (
        owner_id, topic_id, generation_id, source_id, version_sha256, start_offset, end_offset
    ),
    FOREIGN KEY (owner_id, topic_id)
        REFERENCES vka_vector.scopes(owner_id, scope_id) ON DELETE CASCADE,
    CHECK (valid_from IS NULL OR valid_until IS NULL OR valid_from < valid_until),
    CHECK ((status = 'pending') = (reviewed_at IS NULL))
);

CREATE INDEX knowledge_proposals_review
    ON vka_chat.knowledge_proposals(owner_id, topic_id, status, created_at, proposal_id);
CREATE INDEX knowledge_proposals_conflicts
    ON vka_chat.knowledge_proposals(owner_id, topic_id, subject, predicate, object)
    WHERE status IN ('pending','accepted');
