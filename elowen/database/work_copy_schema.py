
from pathlib import Path

from elowen.config import DATABASE_PATH


WORK_COPY_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_copies (
    id TEXT PRIMARY KEY,

    evidence_id TEXT NOT NULL,

    case_id INTEGER NOT NULL,

    filename TEXT NOT NULL,

    stored_path TEXT NOT NULL UNIQUE,

    created_at TEXT NOT NULL,

    created_by TEXT NOT NULL,

    purpose TEXT NOT NULL,

    size_bytes INTEGER NOT NULL,

    md5 TEXT NOT NULL,

    sha1 TEXT NOT NULL,

    sha256 TEXT NOT NULL,

    FOREIGN KEY (evidence_id)
        REFERENCES evidences(id)
        ON DELETE RESTRICT,

    FOREIGN KEY (case_id)
        REFERENCES cases(id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_work_copy_evidence
ON work_copies(evidence_id);

CREATE INDEX IF NOT EXISTS idx_work_copy_case
ON work_copies(case_id);
"""


def initialize_work_copy_database(
    db_path: Path = DATABASE_PATH
) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path)
