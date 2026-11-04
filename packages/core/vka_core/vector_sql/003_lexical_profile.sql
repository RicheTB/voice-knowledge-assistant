-- Old generations remain dense-readable. Reimport explicitly to build FTS in a new generation.
ALTER TABLE vka_vector.generations ADD COLUMN lexical_profile_id text;
ALTER TABLE vka_vector.generations ADD CONSTRAINT lexical_profile_nonempty
    CHECK (lexical_profile_id IS NULL OR length(lexical_profile_id) BETWEEN 1 AND 512);
