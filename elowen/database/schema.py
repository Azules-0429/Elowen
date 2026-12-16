
from pathlib import Path

from elowen.config import DATABASE_PATH


SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_number TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    investigator TEXT NOT NULL,
    analysis_date TEXT NOT NULL,
    evidence_type TEXT NOT NULL DEFAULT 'WhatsApp',
    description TEXT NOT NULL,
    observations TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'OPEN'
        CHECK (status IN ('OPEN', 'CLOSED')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def initialize_database(
    db_path: Path = DATABASE_PATH
) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path, target_version=1)
