-- Additive extension: existing source jobs and fingerprints retain their meaning.
ALTER TABLE vka_source.runs ADD COLUMN supplement jsonb;
ALTER TABLE vka_source.runs ADD COLUMN no_new_information boolean NOT NULL DEFAULT false;
ALTER TABLE vka_source.runs ADD CONSTRAINT supplement_object CHECK (
    supplement IS NULL OR (network AND jsonb_typeof(supplement)='object')
);
ALTER TABLE vka_source.runs ADD CONSTRAINT unchanged_supplement CHECK (
    NOT no_new_information OR (supplement IS NOT NULL AND result_import_id IS NULL)
);

CREATE OR REPLACE FUNCTION vka_source.protect_completion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.kind='source_collect' AND NEW.state='succeeded' THEN
    IF NOT EXISTS (
        SELECT 1 FROM vka_source.runs r JOIN vka_queue.import_jobs j
          ON j.task_id=r.result_import_id AND j.owner_id=r.owner_id AND j.scope_id=r.scope_id
        WHERE r.task_id=NEW.id
    ) AND NOT EXISTS (
        SELECT 1 FROM vka_source.runs r
        JOIN vka_vector.scopes s ON s.owner_id=r.owner_id AND s.scope_id=r.scope_id
        WHERE r.task_id=NEW.id AND r.no_new_information AND r.supplement IS NOT NULL
          AND r.result_import_id IS NULL
          AND s.data_revision=r.base_data_revision AND s.index_revision=r.base_index_revision
          AND (SELECT count(*) FROM vka_source.items i WHERE i.task_id=r.task_id)
              = jsonb_array_length(r.specifications)
          AND NOT EXISTS (
              SELECT 1 FROM vka_source.items i
              LEFT JOIN vka_vector.sources src ON src.owner_id=r.owner_id
                AND src.scope_id=r.scope_id AND src.source_id=i.source_id AND NOT src.deleted
              LEFT JOIN vka_vector.versions v ON v.version_id=src.current_version_id
              WHERE i.task_id=r.task_id AND v.version_sha256 IS DISTINCT FROM i.version_sha256
          )
    ) THEN
        RAISE EXCEPTION 'collection index task or unchanged supplement is not recorded';
    END IF;
    END IF;
    RETURN NEW;
END;
$$;
