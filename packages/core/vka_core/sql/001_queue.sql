CREATE TABLE vka_queue.tasks (
 id uuid PRIMARY KEY,
 key text NOT NULL UNIQUE CHECK (char_length(key) BETWEEN 1 AND 128),
 kind text NOT NULL DEFAULT 'noop' CHECK (kind = 'noop'),
 state text NOT NULL CHECK (state IN ('queued','running','succeeded','cancelled','failed')),
 attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
 max_attempts integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 10),
 deadline_seconds integer NOT NULL CHECK (deadline_seconds BETWEEN 1 AND 86400),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 deadline_at timestamptz NOT NULL,
 available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 lease_token uuid,
 lease_expires_at timestamptz,
 worker_id text,
 CHECK ((state = 'running') = (lease_token IS NOT NULL)),
 CHECK ((lease_token IS NULL) = (lease_expires_at IS NULL))
);
CREATE INDEX tasks_ready ON vka_queue.tasks (available_at, created_at) WHERE state = 'queued';
CREATE INDEX tasks_expired ON vka_queue.tasks (lease_expires_at) WHERE state = 'running';
CREATE TABLE vka_queue.events (
 event_id uuid PRIMARY KEY,
 task_id uuid NOT NULL REFERENCES vka_queue.tasks(id),
 state text NOT NULL,
 attempts integer NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX events_task ON vka_queue.events (task_id, created_at, event_id);
