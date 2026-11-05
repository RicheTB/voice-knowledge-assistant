-- Durable, bounded events from the same transaction as each response transition.
ALTER TABLE vka_chat.responses ADD COLUMN stream_seq bigint NOT NULL DEFAULT 0;
ALTER TABLE vka_chat.responses ADD COLUMN batch_seq bigint NOT NULL DEFAULT 0;
ALTER TABLE vka_chat.responses ADD CONSTRAINT chat_stream_bound
    CHECK (stream_seq BETWEEN 0 AND 512 AND batch_seq BETWEEN 0 AND stream_seq);

CREATE TABLE vka_chat.response_events (
    response_id uuid NOT NULL REFERENCES vka_chat.responses(response_id),
    stream_seq bigint NOT NULL CHECK (stream_seq BETWEEN 1 AND 512),
    kind text NOT NULL CHECK (kind IN ('started','text','terminal')),
    batch_seq bigint,
    text text,
    state text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (response_id,stream_seq),
    CHECK ((kind='text' AND batch_seq IS NOT NULL AND batch_seq>0 AND text IS NOT NULL
            AND octet_length(text) BETWEEN 1 AND 1024 AND state IS NULL)
        OR (kind IN ('started','terminal') AND batch_seq IS NULL AND text IS NULL
            AND state IS NOT NULL AND state IN ('running','succeeded','failed','cancelled')))
);

CREATE FUNCTION vka_chat.capture_response_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    seq bigint := NEW.stream_seq;
    batch bigint := NEW.batch_seq;
    body text;
    fragment text := '';
    character text;
    pos integer;
BEGIN
    IF TG_OP='UPDATE' AND NEW.state=OLD.state THEN
        RETURN NEW;
    END IF;
    IF NEW.state='succeeded' THEN
        body := NEW.result->>'answer';
        FOR pos IN 1..length(body) LOOP
            character := substr(body,pos,1);
            IF octet_length(fragment||character)>1024 THEN
                seq := seq+1; batch := batch+1;
                INSERT INTO vka_chat.response_events(response_id,stream_seq,kind,batch_seq,text)
                    VALUES (NEW.response_id,seq,'text',batch,fragment);
                fragment := '';
            END IF;
            fragment := fragment||character;
        END LOOP;
        IF fragment<>'' THEN
            seq := seq+1; batch := batch+1;
            INSERT INTO vka_chat.response_events(response_id,stream_seq,kind,batch_seq,text)
                VALUES (NEW.response_id,seq,'text',batch,fragment);
        END IF;
    END IF;
    seq := seq+1;
    INSERT INTO vka_chat.response_events(response_id,stream_seq,kind,state)
        VALUES (NEW.response_id,seq,
                CASE WHEN NEW.state='running' THEN 'started' ELSE 'terminal' END,NEW.state);
    -- This update does not name state, so cannot recursively fire this trigger.
    UPDATE vka_chat.responses SET stream_seq=seq,batch_seq=batch
        WHERE response_id=NEW.response_id;
    RETURN NEW;
END $$;

CREATE TRIGGER chat_response_events AFTER INSERT OR UPDATE OF state ON vka_chat.responses
    FOR EACH ROW EXECUTE FUNCTION vka_chat.capture_response_event();
