CREATE TABLE arcade_spans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    span_code text NOT NULL UNIQUE,
    site_name text NOT NULL,
    lip_projection_mm integer NOT NULL CHECK (lip_projection_mm BETWEEN 50 AND 4000),
    pedestrian_line_mm integer NOT NULL CHECK (pedestrian_line_mm BETWEEN 75 AND 6000),
    clearance_mm integer NOT NULL CHECK (clearance_mm BETWEEN 10 AND 500),
    CHECK (pedestrian_line_mm > lip_projection_mm + clearance_mm)
);

CREATE TABLE span_trials (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    span_id bigint NOT NULL REFERENCES arcade_spans(id),
    revision integer NOT NULL CHECK (revision >= 1),
    calibration_id bigint NOT NULL REFERENCES tile_calibrations(id),
    slope_deg double precision NOT NULL CHECK (slope_deg BETWEEN 3 AND 40),
    rain_mm_h double precision NOT NULL CHECK (rain_mm_h BETWEEN 3 AND 180),
    crosswind_m_s double precision NOT NULL CHECK (crosswind_m_s BETWEEN -12 AND 12),
    predicted_from_wall_mm double precision NOT NULL,
    estimated_upper_mm double precision NOT NULL CHECK (estimated_upper_mm >= predicted_from_wall_mm),
    status text NOT NULL CHECK (status IN ('awaiting_field', 'retest_required', 'signed')),
    rejection text,
    signed_by bigint REFERENCES users(id),
    signed_at timestamptz,
    UNIQUE (span_id, revision),
    CHECK ((status = 'signed') = (signed_by IS NOT NULL AND signed_at IS NOT NULL))
);
CREATE UNIQUE INDEX single_signed_span ON span_trials (span_id) WHERE status = 'signed';

CREATE TABLE field_readings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    span_trial_id bigint NOT NULL REFERENCES span_trials(id),
    field_ticket text NOT NULL UNIQUE,
    measured_from_wall_mm double precision NOT NULL CHECK (measured_from_wall_mm BETWEEN 0 AND 6000),
    rain_mm_h double precision NOT NULL CHECK (rain_mm_h BETWEEN 3 AND 180),
    crosswind_m_s double precision NOT NULL CHECK (crosswind_m_s BETWEEN -12 AND 12),
    observed_by bigint NOT NULL REFERENCES users(id),
    entered_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX field_readings_by_trial ON field_readings (span_trial_id, id);
