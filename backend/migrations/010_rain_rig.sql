CREATE TABLE tile_profiles (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL,
    revision integer NOT NULL CHECK (revision BETWEEN 1 AND 99),
    lip_style text NOT NULL CHECK (lip_style IN ('channel', 'hook', 'flat')),
    width_mm integer NOT NULL CHECK (width_mm BETWEEN 60 AND 450),
    supplier text NOT NULL,
    UNIQUE (code, revision)
);

CREATE TABLE rain_trials (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tile_id bigint NOT NULL REFERENCES tile_profiles(id),
    rig_session text NOT NULL,
    tray_file text NOT NULL,
    reading_no integer NOT NULL CHECK (reading_no BETWEEN 1 AND 1000),
    measured_on date NOT NULL,
    slope_deg double precision NOT NULL CHECK (slope_deg BETWEEN 3 AND 40),
    rain_mm_h double precision NOT NULL CHECK (rain_mm_h BETWEEN 3 AND 180),
    crosswind_m_s double precision NOT NULL CHECK (crosswind_m_s BETWEEN -12 AND 12),
    landing_mm double precision NOT NULL CHECK (landing_mm BETWEEN 0 AND 2000),
    UNIQUE (tile_id, rig_session, reading_no)
);
CREATE INDEX rain_trials_tile_date ON rain_trials (tile_id, measured_on, id);
