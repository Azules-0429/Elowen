"""Append-only persistence for provenance-bound document analysis results."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import uuid

from elowen.database.connection import get_connection


MAX_PERSISTED_RESULT_BYTES = 16 * 1024 * 1024


class DocumentRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def record_analysis(self, analysis, *, actor):
        """Append a bounded result; never replace a prior run or source record."""
        encoded = {
            "metadata": _json(analysis.metadata),
            "text_sections": _json(analysis.text_sections),
            "tables": _json(analysis.tables),
            "warnings": _json(analysis.warnings),
            "limitations": _json(analysis.limitations),
        }
        if sum(len(value.encode("utf-8")) for value in encoded.values()) > MAX_PERSISTED_RESULT_BYTES:
            raise ValueError("Document result exceeds the local persistence limit.")
        result_id = str(uuid.uuid4())
        with closing(get_connection(self.db_path)) as connection:
            connection.execute("""INSERT INTO document_analysis_results (
                id,case_id,evidence_id,work_copy_id,analysis_id,attachment_id,source_sha256,
                detected_format,status,analyzer_version,metadata_json,text_sections_json,
                tables_json,warnings_json,limitations_json,created_at_utc,actor)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (result_id, analysis.case_id, analysis.evidence_id, analysis.work_copy_id,
                 analysis.analysis_id, analysis.attachment_id, analysis.source_sha256,
                 analysis.detected_format.value, analysis.status.value, analysis.analyzer_version,
                 encoded["metadata"], encoded["text_sections"], encoded["tables"],
                 encoded["warnings"], encoded["limitations"],
                 datetime.now(timezone.utc).isoformat(), actor))
            connection.commit()
        return result_id

    def list_history(self, *, case_id, evidence_id, work_copy_id, analysis_id, attachment_id):
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute("""SELECT id,case_id,evidence_id,work_copy_id,
                analysis_id,attachment_id,source_sha256,detected_format,status,analyzer_version,
                metadata_json,text_sections_json,tables_json,warnings_json,limitations_json,
                created_at_utc,actor FROM document_analysis_results
                WHERE case_id=? AND evidence_id=? AND work_copy_id=? AND analysis_id=?
                    AND attachment_id=? ORDER BY created_at_utc DESC,id DESC""",
                (case_id, evidence_id, work_copy_id, analysis_id, attachment_id)).fetchall()
        return tuple(dict(row) for row in rows)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
