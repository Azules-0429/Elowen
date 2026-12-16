"""Versioned, additive SQLite schema migrations."""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from elowen.config import DATABASE_PATH
from elowen.database.connection import get_connection


LATEST_SCHEMA_VERSION = 12


def _execute_script(connection, script):
    """Execute a schema script without executescript's implicit commit."""
    for statement in script.split(";"):
        statement = statement.strip()
        if statement:
            connection.execute(statement)


def _migration_scripts():
    # Imports are local to avoid a cycle with the legacy initializer wrappers.
    from elowen.database.schema import SCHEMA
    from elowen.database.evidence_schema import EVIDENCE_SCHEMA
    from elowen.database.audit_schema import AUDIT_SCHEMA
    from elowen.database.work_copy_schema import WORK_COPY_SCHEMA
    from elowen.database.analysis_schema import ANALYSIS_SCHEMA
    from elowen.database.intelligence_schema import INTELLIGENCE_SCHEMA

    return {
        1: SCHEMA,
        2: EVIDENCE_SCHEMA,
        3: AUDIT_SCHEMA,
        4: WORK_COPY_SCHEMA,
        5: ANALYSIS_SCHEMA,
        6: INTELLIGENCE_SCHEMA,
        7: """
            ALTER TABLE intelligence_runs ADD COLUMN result_hash_version TEXT NOT NULL
                DEFAULT 'EIE_CANONICAL_JSON_SHA256_V1_LEGACY';
        """,
        8: """
            CREATE TABLE report_generations (
                id TEXT PRIMARY KEY,
                case_id INTEGER NOT NULL,
                evidence_id TEXT NOT NULL,
                analysis_id TEXT NOT NULL,
                intelligence_run_id TEXT NOT NULL,
                result_sha256 TEXT NOT NULL,
                result_hash_version TEXT NOT NULL,
                analytical_reference_sha256 TEXT NOT NULL,
                manifest_sha256 TEXT NOT NULL,
                output_directory TEXT NOT NULL,
                generated_at_utc TEXT NOT NULL,
                generated_by TEXT NOT NULL,
                audit_event_id TEXT,
                audit_event_hash TEXT,
                FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
                FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
                FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
                FOREIGN KEY(intelligence_run_id) REFERENCES intelligence_runs(id) ON DELETE RESTRICT
            );
            CREATE INDEX idx_reports_case ON report_generations(case_id, generated_at_utc);
            CREATE INDEX idx_reports_eie_run ON report_generations(intelligence_run_id);
        """,
        9: """
            CREATE TABLE multimedia_derived_artifacts (
                id TEXT PRIMARY KEY,
                intelligence_run_id TEXT NOT NULL,
                attachment_id TEXT NOT NULL,
                artifact_type TEXT NOT NULL CHECK(artifact_type IN
                    ('VIDEO_FRAME','WAVEFORM','SPECTROGRAM','IMAGE_HISTOGRAM')),
                sequence INTEGER NOT NULL CHECK(sequence >= 0),
                timestamp_seconds REAL,
                media_sha256 TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,
                mime_type TEXT NOT NULL CHECK(mime_type = 'image/png'),
                payload BLOB NOT NULL CHECK(length(payload) <= 2097152),
                metadata_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                UNIQUE(intelligence_run_id, attachment_id, artifact_type, sequence),
                FOREIGN KEY(intelligence_run_id) REFERENCES intelligence_runs(id) ON DELETE RESTRICT,
                FOREIGN KEY(attachment_id) REFERENCES attachments(id) ON DELETE RESTRICT
            );
            CREATE INDEX idx_multimedia_artifacts_run
                ON multimedia_derived_artifacts(intelligence_run_id, attachment_id, artifact_type);
        """,
        10: """
            CREATE TABLE attachment_message_references (
                id TEXT PRIMARY KEY,
                reference_id TEXT NOT NULL,
                analysis_id TEXT NOT NULL,
                attachment_id TEXT,
                conversation_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                source_reference_id TEXT,
                referenced_name TEXT NOT NULL,
                match_status TEXT NOT NULL CHECK(match_status IN
                    ('EXACT_NAME_MATCH','AMBIGUOUS_MATCH','REFERENCED_MISSING')),
                candidate_count INTEGER NOT NULL CHECK(candidate_count >= 0),
                FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
                FOREIGN KEY(attachment_id) REFERENCES attachments(id) ON DELETE RESTRICT,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE RESTRICT,
                FOREIGN KEY(message_id) REFERENCES messages(id) ON DELETE RESTRICT,
                FOREIGN KEY(source_reference_id) REFERENCES source_references(id) ON DELETE RESTRICT
            );
            CREATE INDEX idx_attachment_message_refs_scope
                ON attachment_message_references(analysis_id, conversation_id, attachment_id);
            CREATE INDEX idx_attachment_message_refs_message
                ON attachment_message_references(message_id, reference_id);
        """,
        11: """
            ALTER TABLE attachment_message_references ADD COLUMN source_start_offset INTEGER;
            ALTER TABLE attachment_message_references ADD COLUMN source_end_offset INTEGER;
            ALTER TABLE attachment_message_references ADD COLUMN normalized_name TEXT NOT NULL DEFAULT '';
            ALTER TABLE attachment_message_references ADD COLUMN matched_member_name TEXT;
        """,
        12: """
            CREATE TABLE document_analysis_results (
                id TEXT PRIMARY KEY,
                case_id INTEGER NOT NULL,
                evidence_id TEXT NOT NULL,
                work_copy_id TEXT NOT NULL,
                analysis_id TEXT NOT NULL,
                attachment_id TEXT NOT NULL,
                source_sha256 TEXT NOT NULL CHECK(length(source_sha256) = 64),
                detected_format TEXT NOT NULL,
                status TEXT NOT NULL,
                analyzer_version TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                text_sections_json TEXT NOT NULL,
                tables_json TEXT NOT NULL,
                warnings_json TEXT NOT NULL,
                limitations_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                actor TEXT NOT NULL,
                FOREIGN KEY(case_id) REFERENCES cases(id) ON DELETE RESTRICT,
                FOREIGN KEY(evidence_id) REFERENCES evidences(id) ON DELETE RESTRICT,
                FOREIGN KEY(work_copy_id) REFERENCES work_copies(id) ON DELETE RESTRICT,
                FOREIGN KEY(analysis_id) REFERENCES analysis_runs(id) ON DELETE RESTRICT,
                FOREIGN KEY(attachment_id) REFERENCES attachments(id) ON DELETE RESTRICT
            );
            CREATE INDEX idx_document_results_context
                ON document_analysis_results(case_id, evidence_id, work_copy_id, analysis_id,
                    attachment_id, created_at_utc);
        """,
    }


def get_schema_version(db_path: Path = DATABASE_PATH) -> int:
    path = Path(db_path)
    if not path.exists():
        return 0

    with closing(get_connection(path)) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        if not exists:
            return 0
        row = connection.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
        ).fetchone()
        return int(row["version"])


def apply_migrations(
    db_path: Path = DATABASE_PATH,
    target_version: int = LATEST_SCHEMA_VERSION,
) -> int:
    """Apply additive migrations up to target_version and preserve existing rows."""
    if not 0 <= target_version <= LATEST_SCHEMA_VERSION:
        raise ValueError("Unsupported database schema version.")

    scripts = _migration_scripts()
    with closing(get_connection(db_path)) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at_utc TEXT NOT NULL
            )
            """
        )
        connection.commit()

        for version in range(1, target_version + 1):
            applied = connection.execute(
                "SELECT 1 FROM schema_migrations WHERE version = ?",
                (version,),
            ).fetchone()
            if applied:
                continue

            try:
                connection.execute("BEGIN IMMEDIATE")
                _execute_script(connection, scripts[version])
                connection.execute(
                    "INSERT INTO schema_migrations(version, applied_at_utc) VALUES (?, ?)",
                    (
                        version,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    return target_version
