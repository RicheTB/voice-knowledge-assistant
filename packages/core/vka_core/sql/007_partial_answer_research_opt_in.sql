-- Existing grants did not include partial-answer collection; require a fresh explicit opt-in.
ALTER TABLE vka_research.policies
    ADD COLUMN partial_answers_enabled boolean NOT NULL DEFAULT false;
