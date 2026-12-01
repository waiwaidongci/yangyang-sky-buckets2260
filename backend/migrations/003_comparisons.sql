-- Shared lighting band tables and early/late shift comparisons.
CREATE TABLE band_tables (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    boundaries jsonb NOT NULL CHECK (
        jsonb_typeof(boundaries) = 'array' AND jsonb_array_length(boundaries) BETWEEN 3 AND 11
    ),
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
    suspension_reason text,
    suspended_by uuid REFERENCES users(id),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'suspended') = (suspension_reason IS NOT NULL))
);
CREATE TABLE comparisons (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    table_id uuid NOT NULL REFERENCES band_tables(id),
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    created_by uuid NOT NULL REFERENCES users(id),
    request_key text,
    parameters jsonb NOT NULL,
    report jsonb NOT NULL CHECK (jsonb_typeof(report) = 'object'),
    handoff jsonb,
    handed_off_at timestamptz,
    overbooked boolean NOT NULL DEFAULT false,
    completed_at timestamptz,
    verification jsonb,
    restored_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key),
    CHECK ((handoff IS NOT NULL) = (handed_off_at IS NOT NULL)),
    CHECK (verification IS NULL OR completed_at IS NOT NULL)
);
CREATE TABLE late_readings (
    comparison_id uuid NOT NULL REFERENCES comparisons(id) ON DELETE CASCADE,
    observation_id text NOT NULL,
    light_umol double precision NOT NULL CHECK (light_umol BETWEEN 0 AND 2700),
    shade_pct double precision NOT NULL CHECK (shade_pct BETWEEN 0 AND 100),
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (comparison_id, observation_id)
);
CREATE INDEX comparisons_table ON comparisons (table_id, created_at DESC);
CREATE INDEX comparisons_recent ON comparisons (created_at DESC, id DESC);
