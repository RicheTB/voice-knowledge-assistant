-- Explicitly applied after vector and chat migrations. USD integer micro-units.
CREATE TABLE vka_billing.accounts (
    owner_id text PRIMARY KEY REFERENCES vka_chat.owner_context(owner_id),
    version bigint NOT NULL CHECK (version > 0),
    monthly_limit_microusd bigint NOT NULL CHECK (monthly_limit_microusd BETWEEN 1 AND 1000000000000),
    frozen boolean NOT NULL DEFAULT false
);
CREATE TABLE vka_billing.months (
    owner_id text NOT NULL REFERENCES vka_billing.accounts(owner_id),
    month text NOT NULL CHECK (month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
    spent numeric NOT NULL DEFAULT 0 CHECK (spent >= 0 AND spent = trunc(spent)),
    reserved numeric NOT NULL DEFAULT 0 CHECK (reserved >= 0 AND reserved = trunc(reserved)),
    PRIMARY KEY (owner_id, month)
);
CREATE TABLE vka_billing.grants (
    owner_id text NOT NULL REFERENCES vka_billing.accounts(owner_id),
    topic_id text NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    active boolean NOT NULL,
    spec jsonb NOT NULL,
    expires_at timestamptz NOT NULL,
    spent numeric NOT NULL DEFAULT 0 CHECK (spent >= 0 AND spent = trunc(spent)),
    reserved numeric NOT NULL DEFAULT 0 CHECK (reserved >= 0 AND reserved = trunc(reserved)),
    PRIMARY KEY (owner_id, topic_id),
    FOREIGN KEY (owner_id, topic_id) REFERENCES vka_vector.scopes(owner_id, scope_id)
);
CREATE TABLE vka_billing.operations (
    operation_id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    topic_id text NOT NULL,
    response_id uuid NOT NULL UNIQUE REFERENCES vka_chat.responses(response_id),
    dispatch_token uuid NOT NULL UNIQUE,
    month text NOT NULL,
    grant_version bigint NOT NULL CHECK (grant_version > 0),
    spec jsonb NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    data_kinds jsonb NOT NULL,
    snapshot jsonb,
    context_revision bigint NOT NULL CHECK (context_revision >= 0),
    input_tokens_bound bigint NOT NULL CHECK (input_tokens_bound BETWEEN 1 AND 1048576),
    output_tokens_bound bigint NOT NULL CHECK (output_tokens_bound BETWEEN 1 AND 8192),
    reserved_microusd bigint NOT NULL CHECK (reserved_microusd BETWEEN 1 AND 1000000000000),
    state text NOT NULL CHECK (state IN ('dispatching','unknown','settled','released')),
    input_tokens bigint CHECK (input_tokens >= 0),
    output_tokens bigint CHECK (output_tokens >= 0),
    actual_microusd numeric CHECK (actual_microusd >= 0 AND actual_microusd = trunc(actual_microusd)),
    overrun boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deadline_at timestamptz NOT NULL,
    FOREIGN KEY (owner_id, topic_id) REFERENCES vka_billing.grants(owner_id, topic_id),
    FOREIGN KEY (owner_id, month) REFERENCES vka_billing.months(owner_id, month),
    CHECK ((state IN ('settled','released')) = (actual_microusd IS NOT NULL)),
    CHECK ((state = 'settled') = (input_tokens IS NOT NULL AND output_tokens IS NOT NULL)),
    CHECK ((input_tokens IS NULL) = (output_tokens IS NULL))
);
CREATE INDEX billing_operations_topic ON vka_billing.operations(owner_id,topic_id,operation_id);
CREATE INDEX billing_operations_recover ON vka_billing.operations(owner_id,deadline_at,operation_id)
    WHERE state='dispatching';
-- An immutable receipt binds the owner-wide key to the entire settlement/audit event.
CREATE TABLE vka_billing.receipts (
    owner_id text NOT NULL REFERENCES vka_billing.accounts(owner_id),
    receipt_key text NOT NULL CHECK (length(receipt_key) BETWEEN 1 AND 128),
    operation_id uuid NOT NULL REFERENCES vka_billing.operations(operation_id),
    event jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (owner_id,receipt_key)
);
