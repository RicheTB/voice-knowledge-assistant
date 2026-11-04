-- Workspace metadata is separate from index/fact revisions.
CREATE TABLE vka_vector.topic_labels (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    PRIMARY KEY (owner_id, scope_id),
    FOREIGN KEY (owner_id, scope_id) REFERENCES vka_vector.scopes(owner_id, scope_id)
);
