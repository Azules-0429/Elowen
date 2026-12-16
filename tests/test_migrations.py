import sqlite3

from elowen.database.migrations import (
    LATEST_SCHEMA_VERSION,
    apply_migrations,
    get_schema_version,
)
from elowen.database.work_copy_schema import initialize_work_copy_database


def test_upgrade_legacy_case_database_preserves_records(tmp_path):
    db_path = tmp_path / "legacy.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        """
        CREATE TABLE cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            case_number TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            investigator TEXT NOT NULL,
            analysis_date TEXT NOT NULL,
            evidence_type TEXT NOT NULL DEFAULT 'WhatsApp',
            description TEXT NOT NULL,
            observations TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT INTO cases(case_number, name, investigator, analysis_date, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("LEGACY-001", "Synthetic case", "Test operator", "2026-11-26", "Synthetic record", "t0", "t0"),
    )
    connection.commit()
    connection.close()

    initialize_work_copy_database(db_path)

    connection = sqlite3.connect(db_path)
    assert connection.execute(
        "SELECT case_number, name FROM cases"
    ).fetchall() == [("LEGACY-001", "Synthetic case")]
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    assert {
        "cases", "evidences", "audit_events", "work_copies", "schema_migrations",
        "analysis_runs", "conversations", "participants", "contacts", "groups",
        "group_members", "messages", "attachments", "parser_warnings", "source_references",
        "intelligence_runs", "intelligence_artifacts", "multimedia_results", "findings",
        "finding_evidence", "finding_sources", "finding_revisions", "vcard_imports", "vcard_contacts",
        "report_generations",
        "multimedia_derived_artifacts",
        "attachment_message_references",
        "document_analysis_results",
    } <= tables
    connection.close()
    assert get_schema_version(db_path) == LATEST_SCHEMA_VERSION


def test_incremental_migrations_are_idempotent(tmp_path):
    db_path = tmp_path / "incremental.db"
    assert apply_migrations(db_path, target_version=1) == 1
    assert get_schema_version(db_path) == 1
    assert apply_migrations(db_path, target_version=LATEST_SCHEMA_VERSION) == LATEST_SCHEMA_VERSION
    assert apply_migrations(db_path, target_version=LATEST_SCHEMA_VERSION) == LATEST_SCHEMA_VERSION
    assert get_schema_version(db_path) == LATEST_SCHEMA_VERSION


def test_hash_version_migration_preserves_legacy_result_hashes(tmp_path):
    db_path = tmp_path / "legacy-eie-v6.db"
    apply_migrations(db_path, target_version=6)
    legacy_hash = "ab" * 32
    connection = sqlite3.connect(db_path)
    connection.execute("""INSERT INTO intelligence_runs
        (id,case_id,analysis_id,evidence_id,config_sha256,config_json,engine_version,
         started_at_utc,status,result_sha256,summary_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        ("legacy-run", 1, "legacy-analysis", "legacy-evidence", "cd" * 32, "{}",
         "1.0.0", "2026-01-01T00:00:00+00:00", "COMPLETED", legacy_hash, "{}"))
    connection.commit()
    connection.close()

    apply_migrations(db_path, target_version=LATEST_SCHEMA_VERSION)

    connection = sqlite3.connect(db_path)
    row = connection.execute(
        "SELECT result_sha256,result_hash_version FROM intelligence_runs WHERE id='legacy-run'"
    ).fetchone()
    connection.close()
    assert row == (legacy_hash, "EIE_CANONICAL_JSON_SHA256_V1_LEGACY")


def test_v11_adds_reference_offsets_without_rewriting_existing_rows(tmp_path):
    db_path = tmp_path / "v10-references.db"
    apply_migrations(db_path, target_version=10)
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA foreign_keys=OFF")
    connection.execute("""INSERT INTO attachment_message_references
        (id,reference_id,analysis_id,attachment_id,conversation_id,message_id,source_reference_id,
         referenced_name,match_status,candidate_count)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        ("ref-row", "stable-ref", "analysis", None, "conversation", "message", None,
         "original\u200efile.jpg", "REFERENCED_MISSING", 0))
    connection.commit(); connection.close()

    apply_migrations(db_path, target_version=LATEST_SCHEMA_VERSION)
    connection = sqlite3.connect(db_path)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(attachment_message_references)")}
    row = connection.execute("""SELECT reference_id,referenced_name,candidate_count,
        source_start_offset,source_end_offset,normalized_name,matched_member_name
        FROM attachment_message_references WHERE id='ref-row'""").fetchone()
    connection.close()
    assert {"source_start_offset", "source_end_offset", "normalized_name", "matched_member_name"} <= columns
    assert row == ("stable-ref", "original\u200efile.jpg", 0, None, None, "", None)
