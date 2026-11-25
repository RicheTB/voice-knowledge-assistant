-- Keep the durable event body identical to the history and reconnect snapshot
-- when a response carries separately validated unanswered questions.
CREATE OR REPLACE FUNCTION vka_chat.capture_response_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    seq bigint := NEW.stream_seq;
    batch bigint := NEW.batch_seq;
    body text;
    missing_question text;
    fragment text := '';
    character text;
    pos integer;
BEGIN
    IF TG_OP='UPDATE' AND NEW.state=OLD.state THEN
        RETURN NEW;
    END IF;
    IF NEW.state='succeeded' THEN
        body := NEW.result->>'answer';
        IF NEW.result->>'status'='partially_answered' THEN
            body := body || E'\n\n本次未能回答：';
            FOR missing_question IN
                SELECT jsonb_array_elements_text(NEW.result->'unanswered_questions')
            LOOP
                body := body || E'\n- ' || missing_question;
            END LOOP;
        END IF;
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

-- Keep the event trigger definition itself aligned with the transition that
-- produces an event. INSERT still fires because OLD.state is NULL there.
DROP TRIGGER chat_response_events ON vka_chat.responses;
CREATE TRIGGER chat_response_events_insert AFTER INSERT
    ON vka_chat.responses
    FOR EACH ROW
    EXECUTE FUNCTION vka_chat.capture_response_event();
CREATE TRIGGER chat_response_events_update AFTER UPDATE OF state
    ON vka_chat.responses
    FOR EACH ROW
    WHEN (OLD.state IS DISTINCT FROM NEW.state)
    EXECUTE FUNCTION vka_chat.capture_response_event();
