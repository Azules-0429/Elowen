"""Read-only, single-run queries for source-linked geospatial observations."""

from __future__ import annotations

import json
import re
from contextlib import closing

from elowen.database.connection import get_connection


MAX_MESSAGES = 20_000
MAX_ARTIFACTS = 40_000
MAX_MEDIA = 20_000
MAX_SINGLE_MESSAGE_BYTES = 1024 * 1024
MAX_TOTAL_MESSAGE_BYTES = 64 * 1024 * 1024


class GeospatialRepository:
    def __init__(self, db_path):
        self.db_path = db_path

    def load_run_inputs(self, context, *, cancel_event=None):
        """Load bounded text artifacts, original messages and GPS metadata."""
        with closing(get_connection(self.db_path)) as connection:
            run = connection.execute("""SELECT ir.id,ir.case_id,ir.evidence_id,ir.analysis_id,
                    ir.status,ir.result_sha256,r.work_copy_id,r.status AS analysis_status,
                    r.source_hashes_json
                FROM intelligence_runs ir
                JOIN analysis_runs r ON r.id=ir.analysis_id AND r.case_id=ir.case_id
                    AND r.evidence_id=ir.evidence_id
                WHERE ir.id=? AND ir.case_id=? AND ir.evidence_id=? AND ir.analysis_id=?
                    AND r.work_copy_id=? AND ir.status='COMPLETED' AND r.status='COMPLETED'""",
                (context.intelligence_run_id, context.case_id, context.evidence_id,
                 context.analysis_id, context.work_copy_id)).fetchone()
            if run is None:
                raise ValueError("Selected completed EIE run does not match the investigation context.")
            if context.conversation_id:
                conversation = connection.execute("""SELECT 1 FROM conversations
                    WHERE id=? AND analysis_id=?""",
                    (context.conversation_id, context.analysis_id)).fetchone()
                if conversation is None:
                    raise ValueError("Selected conversation does not belong to the analysis context.")
            hashes = _json_dict(run["source_hashes_json"])
            source_sha256 = hashes.get("sha256")
            if not isinstance(source_sha256, str) or re.fullmatch(r"[0-9a-fA-F]{64}", source_sha256) is None:
                raise ValueError("Analysis source hash is missing or malformed.")
            result_sha256 = run["result_sha256"]
            if not isinstance(result_sha256, str) or re.fullmatch(r"[0-9a-fA-F]{64}", result_sha256) is None:
                raise ValueError("Selected EIE result hash is missing or malformed.")

            messages = []
            cursor = connection.execute("""SELECT m.id,m.conversation_id,m.source_reference_id,m.line_start,m.line_end,
                    m.original_timestamp,m.timestamp_local,m.timestamp_quality,
                    CASE WHEN length(CAST(m.text_original AS BLOB))<=? THEN m.text_original ELSE NULL END AS text_original,
                    length(CAST(m.text_original AS BLOB)) AS text_size_bytes,
                    p.name AS participant_label,c.title AS conversation_title,
                    s.source_name,s.source_sha256
                FROM messages m
                LEFT JOIN participants p ON p.id=m.participant_id AND p.analysis_id=m.analysis_id
                LEFT JOIN conversations c ON c.id=m.conversation_id AND c.analysis_id=m.analysis_id
                LEFT JOIN source_references s ON s.id=m.source_reference_id AND s.analysis_id=m.analysis_id
                WHERE m.analysis_id=? AND (instr(lower(m.text_original),'geo:')>0 OR EXISTS
                    (SELECT 1 FROM intelligence_artifacts ia WHERE ia.intelligence_run_id=?
                    AND ia.message_id=m.id AND ia.artifact_type IN ('COORDINATE_TEXT','URL_TEXT','EXIF_GPS_COORDINATE')))
                ORDER BY m.line_start,m.id LIMIT ?""",
                (MAX_SINGLE_MESSAGE_BYTES, context.analysis_id, context.intelligence_run_id,
                 MAX_MESSAGES + 1))
            message_limited = False
            total_message_bytes = 0
            message_text_limited = False
            for index, row in enumerate(cursor):
                _check_cancel(cancel_event)
                if index == MAX_MESSAGES:
                    message_limited = True
                    break
                item = dict(row)
                byte_count = int(item.pop("text_size_bytes") or 0)
                if byte_count > MAX_SINGLE_MESSAGE_BYTES or total_message_bytes + byte_count > MAX_TOTAL_MESSAGE_BYTES:
                    item["text_original"] = None
                    message_text_limited = True
                else:
                    total_message_bytes += byte_count
                messages.append(item)

            artifacts = []
            cursor = connection.execute("""SELECT ia.id,ia.artifact_type,ia.rule_id,ia.value_original,
                    ia.value_normalized,ia.validation_status,ia.detail_json,ia.message_id,
                    ia.source_reference_id,ia.start_offset,ia.end_offset,
                    m.source_reference_id AS message_source_reference_id,m.conversation_id,m.line_start,m.line_end,
                    m.original_timestamp,m.timestamp_local,m.timestamp_quality,
                    p.name AS participant_label,c.title AS conversation_title,
                    s.source_name,s.source_sha256
                FROM intelligence_artifacts ia
                LEFT JOIN messages m ON m.id=ia.message_id AND m.analysis_id=ia.analysis_id
                LEFT JOIN participants p ON p.id=m.participant_id AND p.analysis_id=m.analysis_id
                LEFT JOIN conversations c ON c.id=m.conversation_id AND c.analysis_id=m.analysis_id
                LEFT JOIN source_references s ON s.id=ia.source_reference_id AND s.analysis_id=ia.analysis_id
                WHERE ia.intelligence_run_id=? AND ia.case_id=? AND ia.evidence_id=?
                    AND ia.analysis_id=? AND ia.artifact_type IN
                    ('COORDINATE_TEXT','URL_TEXT','EXIF_GPS_COORDINATE')
                ORDER BY ia.processed_at_utc,ia.id LIMIT ?""",
                (context.intelligence_run_id, context.case_id, context.evidence_id,
                 context.analysis_id, MAX_ARTIFACTS + 1))
            artifact_limited = False
            for index, row in enumerate(cursor):
                _check_cancel(cancel_event)
                if index == MAX_ARTIFACTS:
                    artifact_limited = True
                    break
                item = dict(row)
                if item.get("message_id"):
                    item["source_reference_id"] = (item.get("source_reference_id")
                        or item.get("message_source_reference_id"))
                artifacts.append(item)

            media = []
            cursor = connection.execute("""SELECT a.id AS attachment_id,a.sha256,a.source_reference_id,
                    a.original_name,a.message_id,a.conversation_id,a.size_bytes,
                    s.source_name,s.source_sha256,m.metadata_json,m.status,
                    msg.id AS observed_message_id,msg.source_reference_id AS message_source_reference_id,
                    msg.line_start,msg.line_end,msg.original_timestamp,msg.timestamp_local,
                    msg.timestamp_quality,p.name AS participant_label,
                    c.title AS conversation_title,ms.source_name AS message_source_name,
                    ms.source_sha256 AS message_source_sha256
                FROM multimedia_results m
                JOIN attachments a ON a.id=m.attachment_id AND a.analysis_id=?
                LEFT JOIN source_references s ON s.id=a.source_reference_id AND s.analysis_id=?
                LEFT JOIN messages msg ON msg.id=a.message_id AND msg.analysis_id=a.analysis_id
                LEFT JOIN participants p ON p.id=msg.participant_id AND p.analysis_id=msg.analysis_id
                LEFT JOIN conversations c ON c.id=msg.conversation_id AND c.analysis_id=msg.analysis_id
                LEFT JOIN source_references ms ON ms.id=msg.source_reference_id AND ms.analysis_id=msg.analysis_id
                WHERE m.intelligence_run_id=? AND m.status='READABLE' AND a.media_type='IMAGE'
                ORDER BY a.id LIMIT ?""",
                (context.analysis_id, context.analysis_id, context.intelligence_run_id, MAX_MEDIA + 1))
            media_limited = False
            for index, row in enumerate(cursor):
                _check_cancel(cancel_event)
                if index == MAX_MEDIA:
                    media_limited = True
                    break
                media.append(dict(row))

        return {"source_sha256": source_sha256, "result_sha256": result_sha256,
            "messages": tuple(messages), "artifacts": tuple(artifacts), "media": tuple(media),
            "limits": tuple(name for name, active in (("MESSAGE_ROW_LIMIT", message_limited),
                ("MESSAGE_TEXT_LIMIT", message_text_limited), ("ARTIFACT_LIMIT", artifact_limited),
                ("MEDIA_LIMIT", media_limited)) if active)}


def _json_dict(value):
    try:
        result = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Geospatial operation was cancelled.")
