CREATE TABLE tile_calibrations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tile_id bigint NOT NULL REFERENCES tile_profiles(id),
    sample_through_id bigint NOT NULL REFERENCES rain_trials(id),
    job_id bigint NOT NULL UNIQUE REFERENCES jobs(id),
    requested_by bigint NOT NULL REFERENCES users(id),
    model jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tile_id, sample_through_id),
    UNIQUE (id, tile_id)
);
