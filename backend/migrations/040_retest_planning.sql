-- 当班雨槽补测：名额、候选工况组、领取互斥与读数幂等入账
CREATE TABLE retest_shifts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_date date NOT NULL,
    team text NOT NULL CHECK (team IN ('day', 'night')),
    capacity integer NOT NULL CHECK (capacity BETWEEN 1 AND 50),
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (shift_date, team)
);

CREATE TABLE retest_groups (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shift_id bigint NOT NULL REFERENCES retest_shifts(id),
    tile_id bigint NOT NULL REFERENCES tile_profiles(id),
    group_no integer NOT NULL CHECK (group_no >= 1),
    slope_deg double precision NOT NULL CHECK (slope_deg BETWEEN 3 AND 40),
    rain_mm_h double precision NOT NULL CHECK (rain_mm_h BETWEEN 3 AND 180),
    crosswind_m_s double precision NOT NULL CHECK (crosswind_m_s BETWEEN -12 AND 12),
    -- 清单生成时的打分快照，新读数入账后重排，已领组不动
    uncertainty_score double precision NOT NULL,
    score_detail jsonb NOT NULL,
    status text NOT NULL DEFAULT 'unclaimed'
        CHECK (status IN ('unclaimed', 'claimed', 'submitted', 'cancelled')),
    claimed_by bigint REFERENCES users(id),
    claimed_at timestamptz,
    claim_token text UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    submitted_at timestamptz,
    UNIQUE (shift_id, tile_id, group_no)
);
-- 同一班、同一瓦版、同一工况只保留一个在途（未交）组
CREATE UNIQUE INDEX retest_groups_active_condition
    ON retest_groups (shift_id, tile_id, slope_deg, rain_mm_h, crosswind_m_s)
    WHERE status IN ('unclaimed', 'claimed');
CREATE INDEX retest_groups_shift_status ON retest_groups (shift_id, status, uncertainty_score DESC);

CREATE TABLE retest_readings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    retest_group_id bigint NOT NULL REFERENCES retest_groups(id),
    reading_no integer NOT NULL CHECK (reading_no BETWEEN 1 AND 1000),
    landing_mm double precision NOT NULL CHECK (landing_mm BETWEEN 0 AND 2000),
    measured_on date NOT NULL,
    tray_file text NOT NULL,
    client_token text NOT NULL UNIQUE,
    recorded_by bigint NOT NULL REFERENCES users(id),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (retest_group_id, reading_no)
);
CREATE INDEX retest_readings_group ON retest_readings (retest_group_id, id);
