-- A removal receipt must reference its own rebuild, not an arbitrary user key.
-- Keep the audit mapping even when no bounded rebuild can be scheduled.
CREATE TABLE vka_queue.source_removals (
    owner_id text NOT NULL,
    scope_id text NOT NULL,
    source_id text NOT NULL,
    version_sha256 text NOT NULL CHECK (version_sha256 ~ '^[0-9a-f]{64}$'),
    task_id uuid UNIQUE REFERENCES vka_queue.tasks(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id, scope_id, source_id, version_sha256)
);
