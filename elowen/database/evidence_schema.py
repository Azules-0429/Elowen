
from pathlib import Path

from elowen.config import DATABASE_PATH


EVIDENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS evidences (
    id TEXT PRIMARY KEY,
    case_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    original_path TEXT NOT NULL,
    stored_path TEXT NOT NULL UNIQUE,
    evidence_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    source_modified_at TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    imported_by TEXT NOT NULL,
    md5 TEXT NOT NULL,
    sha1 TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    integrity_status TEXT NOT NULL
        CHECK (
            integrity_status IN (
                'VERIFIED',
                'MODIFIED',
                'MISSING',
                'ERROR'
            )
        ),
    last_verified_at TEXT NOT NULL,

    FOREIGN KEY (case_id)
        REFERENCES cases(id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_evidence_case
ON evidences(case_id);
"""


def initialize_evidence_database(
    db_path: Path = DATABASE_PATH
) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path, target_version=2)
