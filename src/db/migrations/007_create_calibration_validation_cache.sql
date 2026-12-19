-- Durable exact-output cache for leave-one-out calibration validation.
CREATE TABLE IF NOT EXISTS calibration_validation_cache (
    input_fingerprint   CHAR(64) NOT NULL,
    calibration_revision TEXT NOT NULL,
    result              JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (input_fingerprint, calibration_revision)
);
