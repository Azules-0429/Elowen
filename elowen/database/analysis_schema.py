"""Additive schema for WhatsApp analysis results (schema version 5)."""

from pathlib import Path

from elowen.config import DATABASE_PATH

ANALYSIS_SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_runs (
    id TEXT PRIMARY KEY,
    case_id INTEGER NOT NULL,
    evidence_id TEXT NOT NULL,
    work_copy_id TEXT NOT NULL,
    parser TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    configuration_json TEXT NOT NULL,
    started_at_utc TEXT NOT NULL,
    finished_at_utc TEXT,
    status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','FAILED','INVALIDATED')),
    source_hashes_json TEXT NOT NULL,
    error_code TEXT,
    FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
    FOREIGN KEY(work_copy_id) REFERENCES work_copies(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_analysis_case ON analysis_runs(case_id, started_at_utc);
CREATE INDEX IF NOT EXISTS idx_analysis_evidence ON analysis_runs(evidence_id, started_at_utc);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, source_reference_id TEXT,
    title TEXT NOT NULL, conversation_type TEXT NOT NULL CHECK(conversation_type IN ('INDIVIDUAL','GROUP','UNKNOWN')),
    classification_basis TEXT NOT NULL, source_name TEXT NOT NULL,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS participants (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
    name TEXT NOT NULL, phone TEXT, source_identifier TEXT, source_reference_id TEXT,
    message_count INTEGER NOT NULL DEFAULT 0,
    first_activity TEXT, last_activity TEXT,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_participants_analysis ON participants(analysis_id, name);
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, participant_id TEXT NOT NULL,
    source_reference_id TEXT, contact_kind TEXT NOT NULL CHECK(contact_kind IN ('OBSERVED','IDENTIFIED','ADDRESS_BOOK')),
    identification_basis TEXT NOT NULL,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(participant_id) REFERENCES participants(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS groups (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
    name TEXT NOT NULL, membership_completeness TEXT NOT NULL DEFAULT 'OBSERVED_ONLY',
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS group_members (
    group_id TEXT NOT NULL, participant_id TEXT NOT NULL, basis TEXT NOT NULL,
    PRIMARY KEY(group_id, participant_id),
    FOREIGN KEY(group_id) REFERENCES groups(id) ON DELETE RESTRICT,
    FOREIGN KEY(participant_id) REFERENCES participants(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
    participant_id TEXT, source_reference_id TEXT, line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
    byte_offset_start INTEGER, byte_offset_end INTEGER, original_timestamp TEXT,
    timestamp_local TEXT, timestamp_utc TEXT, timestamp_quality TEXT NOT NULL,
    direction TEXT NOT NULL CHECK(direction IN ('SENT','RECEIVED','SYSTEM','UNKNOWN')),
    message_type TEXT NOT NULL, text_original TEXT NOT NULL,
    deleted_indicator INTEGER NOT NULL DEFAULT 0, edited_indicator INTEGER NOT NULL DEFAULT 0,
    call_indicator INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE RESTRICT,
    FOREIGN KEY(participant_id) REFERENCES participants(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_messages_analysis_time ON messages(analysis_id, timestamp_local);
CREATE INDEX IF NOT EXISTS idx_messages_participant ON messages(analysis_id, participant_id);
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, conversation_id TEXT, message_id TEXT,
    source_reference_id TEXT, original_name TEXT NOT NULL, media_type TEXT NOT NULL,
    size_bytes INTEGER, md5 TEXT, sha1 TEXT, sha256 TEXT,
    availability TEXT NOT NULL CHECK(availability IN ('AVAILABLE','REFERENCED_MISSING','MEDIA_OMITTED','UNASSOCIATED','AMBIGUOUS_MATCH')),
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE RESTRICT,
    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS parser_warnings (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, source_reference_id TEXT,
    code TEXT NOT NULL, message TEXT NOT NULL, line_start INTEGER, line_end INTEGER,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS source_references (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL, source_name TEXT NOT NULL,
    source_kind TEXT NOT NULL, source_sha256 TEXT NOT NULL,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT
);
"""


def initialize_analysis_database(db_path: Path = DATABASE_PATH) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path, target_version=5)
