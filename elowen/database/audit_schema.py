
from pathlib import Path

from elowen.config import DATABASE_PATH


AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,

    event_id TEXT NOT NULL UNIQUE,

    case_id INTEGER,

    evidence_id TEXT,

    event_type TEXT NOT NULL,

    actor TEXT NOT NULL,

    timestamp_utc TEXT NOT NULL,

    outcome TEXT NOT NULL
        CHECK (
            outcome IN (
                'SUCCESS',
                'WARNING',
                'FAILURE'
            )
        ),

    details_json TEXT NOT NULL,

    previous_hash TEXT NOT NULL
        CHECK (length(previous_hash) = 64),

    event_hash TEXT NOT NULL
        CHECK (length(event_hash) = 64),

    FOREIGN KEY (case_id)
        REFERENCES cases(id)
        ON DELETE RESTRICT,

    FOREIGN KEY (evidence_id)
        REFERENCES evidences(id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_audit_case
ON audit_events(case_id);

CREATE INDEX IF NOT EXISTS idx_audit_evidence
ON audit_events(evidence_id);

CREATE INDEX IF NOT EXISTS idx_audit_timestamp
ON audit_events(timestamp_utc);

CREATE INDEX IF NOT EXISTS idx_audit_type
ON audit_events(event_type);
"""


def initialize_audit_database(
    db_path: Path = DATABASE_PATH
) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path, target_version=3)
