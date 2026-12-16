"""Additive schema for deterministic intelligence runs and reviewed findings."""

from pathlib import Path

from elowen.config import DATABASE_PATH


INTELLIGENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS intelligence_runs (
    id TEXT PRIMARY KEY,
    case_id INTEGER NOT NULL,
    analysis_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    config_sha256 TEXT NOT NULL,
    config_json TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    started_at_utc TEXT NOT NULL,
    completed_at_utc TEXT,
    status TEXT NOT NULL CHECK(status IN ('RUNNING','COMPLETED','FAILED')),
    result_sha256 TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_intelligence_case ON intelligence_runs(case_id, started_at_utc);
CREATE INDEX IF NOT EXISTS idx_intelligence_replay ON intelligence_runs(analysis_id, config_sha256, status);
CREATE TABLE IF NOT EXISTS intelligence_artifacts (
    id TEXT PRIMARY KEY,
    intelligence_run_id TEXT NOT NULL,
    case_id INTEGER NOT NULL,
    evidence_id TEXT NOT NULL,
    analysis_id TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    value_original TEXT NOT NULL,
    value_normalized TEXT,
    source_reference_id TEXT,
    message_id TEXT,
    start_offset INTEGER,
    end_offset INTEGER,
    validation_status TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    processed_at_utc TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    limitations TEXT NOT NULL,
    FOREIGN KEY(intelligence_run_id) REFERENCES intelligence_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT,
    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_intel_artifact_case_value ON intelligence_artifacts(case_id, artifact_type, value_normalized);
CREATE TABLE IF NOT EXISTS multimedia_results (
    id TEXT PRIMARY KEY,
    intelligence_run_id TEXT NOT NULL,
    attachment_id TEXT NOT NULL,
    format_detected TEXT NOT NULL,
    extension_declared TEXT NOT NULL,
    status TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    FOREIGN KEY(intelligence_run_id) REFERENCES intelligence_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(attachment_id) REFERENCES attachments(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY,
    case_id INTEGER NOT NULL,
    evidence_id TEXT NOT NULL,
    analysis_id TEXT NOT NULL,
    intelligence_run_id TEXT NOT NULL,
    rule_id TEXT,
    rule_version TEXT,
    finding_type TEXT NOT NULL,
    origin TEXT NOT NULL CHECK(origin IN ('AUTOMATIC','MANUAL')),
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    methodology TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    investigator TEXT NOT NULL,
    relevance TEXT NOT NULL DEFAULT 'INFORMATIONAL',
    review_status TEXT NOT NULL CHECK(review_status IN ('CANDIDATE','UNDER_REVIEW','CONFIRMED','REJECTED')),
    observations TEXT NOT NULL DEFAULT '',
    limitations TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    UNIQUE(intelligence_run_id, dedupe_key),
    FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
    FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
    FOREIGN KEY(intelligence_run_id) REFERENCES intelligence_runs(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_findings_case_status ON findings(case_id, review_status, created_at_utc);
CREATE TABLE IF NOT EXISTS finding_evidence (
    finding_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    PRIMARY KEY(finding_id, evidence_id),
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS finding_sources (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL,
    source_reference_id TEXT,
    message_id TEXT,
    artifact_id TEXT,
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE RESTRICT,
    FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT,
    FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE RESTRICT,
    FOREIGN KEY(artifact_id) REFERENCES intelligence_artifacts(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS finding_revisions (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    changed_at_utc TEXT NOT NULL,
    previous_status TEXT,
    new_status TEXT,
    changes_json TEXT NOT NULL,
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_finding_revisions ON finding_revisions(finding_id, changed_at_utc);
CREATE TABLE IF NOT EXISTS vcard_imports (
    id TEXT PRIMARY KEY,
    case_id INTEGER NOT NULL,
    evidence_id TEXT NOT NULL,
    work_copy_id TEXT NOT NULL,
    imported_at_utc TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    UNIQUE(evidence_id, source_sha256),
    FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
    FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
    FOREIGN KEY(work_copy_id) REFERENCES work_copies(id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS vcard_contacts (
    id TEXT PRIMARY KEY,
    import_id TEXT NOT NULL,
    card_index INTEGER NOT NULL,
    name_declared TEXT,
    phones_json TEXT NOT NULL,
    emails_json TEXT NOT NULL,
    identifiers_json TEXT NOT NULL,
    source_start_line INTEGER NOT NULL,
    source_end_line INTEGER NOT NULL,
    FOREIGN KEY(import_id) REFERENCES vcard_imports(id) ON DELETE RESTRICT
);
"""


def initialize_intelligence_database(db_path: Path = DATABASE_PATH) -> None:
    from elowen.database.migrations import apply_migrations

    apply_migrations(db_path)
