"""SQLite access for stable, persisted multimedia references."""

from contextlib import closing

from elowen.database.connection import get_connection


class MultimediaRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def find_navigation_record(self, *, case_id, analysis_id, intelligence_run_id,
                               attachment_id):
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT ir.case_id,ir.analysis_id,ir.id AS intelligence_run_id,
                    a.id AS attachment_id,a.media_type,m.status AS content_status,a.availability,
                    a.sha256,a.analysis_id AS attachment_analysis_id,r.evidence_id AS analysis_evidence_id,
                    r.work_copy_id AS analysis_work_copy_id,
                    ir.evidence_id AS run_evidence_id
                FROM intelligence_runs ir
                JOIN analysis_runs r ON r.id=ir.analysis_id AND r.case_id=ir.case_id
                    AND r.evidence_id=ir.evidence_id
                JOIN attachments a ON a.id=? AND a.analysis_id=ir.analysis_id
                JOIN multimedia_results m ON m.intelligence_run_id=ir.id AND m.attachment_id=a.id
                WHERE ir.id=? AND ir.case_id=? AND ir.analysis_id=?
                    AND ir.status='COMPLETED' AND r.status='COMPLETED'""",
                (attachment_id, intelligence_run_id, case_id, analysis_id)).fetchone()

    def list_results_for_run(self, intelligence_run_id):
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT a.original_name,a.media_type,a.availability,
                    m.format_detected,m.extension_declared,m.status,m.metadata_json,m.warnings_json,
                    a.id,a.sha256,a.size_bytes,r.evidence_id,a.analysis_id
                FROM multimedia_results m
                JOIN intelligence_runs ir ON ir.id=m.intelligence_run_id
                JOIN attachments a ON a.id=m.attachment_id AND a.analysis_id=ir.analysis_id
                JOIN analysis_runs r ON r.id=a.analysis_id
                    AND r.case_id=ir.case_id AND r.evidence_id=ir.evidence_id
                WHERE m.intelligence_run_id=? ORDER BY a.original_name,a.id""",
                (intelligence_run_id,)).fetchall()

    def list_analysis_attachments(self, *, case_id, evidence_id, work_copy_id, analysis_id):
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT r.case_id,r.evidence_id,r.work_copy_id,
                    r.id AS analysis_id,NULL AS intelligence_run_id,
                    a.id AS attachment_id,a.original_name,a.media_type,
                    a.availability,a.sha256,a.size_bytes,'NOT_ANALYZED' AS processing_status
                FROM analysis_runs r
                JOIN cases c ON c.id=r.case_id
                JOIN evidences e ON e.id=r.evidence_id AND e.case_id=r.case_id
                JOIN work_copies w ON w.id=r.work_copy_id AND w.evidence_id=e.id AND w.case_id=e.case_id
                JOIN attachments a ON a.analysis_id=r.id
                WHERE r.id=? AND r.case_id=? AND r.evidence_id=? AND r.work_copy_id=?
                    AND r.status='COMPLETED' AND a.sha256 IS NOT NULL
                ORDER BY a.original_name,a.id""",
                (analysis_id, case_id, evidence_id, work_copy_id)).fetchall()

    def list_attachment_references(self, *, analysis_id, attachment_id):
        """Return occurrence-level message/source provenance for one physical member."""
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT ar.reference_id,ar.message_id,ar.attachment_id,
                    ar.referenced_name AS declared_name,ar.match_status,ar.analysis_id,
                    ar.conversation_id,ar.source_reference_id,s.source_name,
                    m.line_start,m.line_end,ar.candidate_count,ar.source_start_offset,
                    ar.source_end_offset,ar.matched_member_name,c.title AS conversation_title,
                    p.name AS participant_label,m.direction,m.original_timestamp,
                    m.timestamp_local,m.timestamp_quality,m.text_original
                FROM attachment_message_references ar
                JOIN messages m ON m.id=ar.message_id AND m.analysis_id=ar.analysis_id
                    AND m.conversation_id=ar.conversation_id
                JOIN conversations c ON c.id=ar.conversation_id AND c.analysis_id=ar.analysis_id
                LEFT JOIN participants p ON p.id=m.participant_id AND p.analysis_id=m.analysis_id
                LEFT JOIN source_references s ON s.id=ar.source_reference_id
                    AND s.analysis_id=ar.analysis_id
                WHERE ar.analysis_id=? AND ar.attachment_id=?
                ORDER BY ar.conversation_id,ar.message_id,ar.reference_id""",
                (analysis_id, attachment_id)).fetchall()

    def list_unresolved_document_references(self, *, analysis_id):
        """Keep missing/ambiguous document mentions visible without fabricating files."""
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT ar.reference_id,ar.message_id,ar.attachment_id,
                    ar.referenced_name AS declared_name,ar.match_status,ar.analysis_id,
                    ar.conversation_id,ar.source_reference_id,s.source_name,
                    m.line_start,m.line_end,ar.candidate_count,ar.source_start_offset,
                    ar.source_end_offset,ar.matched_member_name,c.title AS conversation_title,
                    p.name AS participant_label,m.direction,m.original_timestamp,
                    m.timestamp_local,m.timestamp_quality,m.text_original
                FROM attachment_message_references ar
                JOIN messages m ON m.id=ar.message_id AND m.analysis_id=ar.analysis_id
                    AND m.conversation_id=ar.conversation_id
                JOIN conversations c ON c.id=ar.conversation_id AND c.analysis_id=ar.analysis_id
                LEFT JOIN participants p ON p.id=m.participant_id AND p.analysis_id=m.analysis_id
                LEFT JOIN source_references s ON s.id=ar.source_reference_id
                    AND s.analysis_id=ar.analysis_id
                WHERE ar.analysis_id=? AND (ar.attachment_id IS NULL
                    OR ar.match_status IN ('AMBIGUOUS_MATCH','REFERENCED_MISSING'))
                    AND (lower(ar.referenced_name) LIKE '%.pdf'
                    OR lower(ar.referenced_name) LIKE '%.docx'
                    OR lower(ar.referenced_name) LIKE '%.xlsx'
                    OR lower(ar.referenced_name) LIKE '%.pptx'
                    OR lower(ar.referenced_name) LIKE '%.txt'
                    OR lower(ar.referenced_name) LIKE '%.csv')
                ORDER BY ar.conversation_id,ar.message_id,ar.reference_id""",
                (analysis_id,)).fetchall()

    def list_findings_for_attachment(self, *, analysis_id, attachment_id):
        """Return findings sourced by messages that reference this physical member."""
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT DISTINCT f.id,f.rule_id,f.rule_version,
                    f.review_status,f.relevance,f.title
                FROM attachment_message_references ar
                JOIN finding_sources fs ON fs.message_id=ar.message_id
                JOIN findings f ON f.id=fs.finding_id AND f.analysis_id=ar.analysis_id
                WHERE ar.analysis_id=? AND ar.attachment_id=?
                ORDER BY f.created_at_utc,f.id""", (analysis_id, attachment_id)).fetchall()

    def find_analysis_attachment(self, *, case_id, evidence_id, work_copy_id,
                                 analysis_id, attachment_id):
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT r.case_id,r.evidence_id,r.work_copy_id,r.id AS analysis_id,
                    a.id AS attachment_id,a.original_name,a.media_type,a.availability,
                    a.sha256,a.size_bytes
                FROM analysis_runs r
                JOIN evidences e ON e.id=r.evidence_id AND e.case_id=r.case_id
                JOIN work_copies w ON w.id=r.work_copy_id AND w.evidence_id=e.id AND w.case_id=e.case_id
                JOIN attachments a ON a.analysis_id=r.id AND a.id=?
                WHERE r.id=? AND r.case_id=? AND r.evidence_id=? AND r.work_copy_id=?
                    AND r.status='COMPLETED'""",
                (attachment_id, analysis_id, case_id, evidence_id, work_copy_id)).fetchone()
