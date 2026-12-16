"""Deterministic, local, provenance-checked WhatsApp intelligence pipeline."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from datetime import date as date_type
import hashlib
import json
from pathlib import Path
import uuid

from elowen.analysis.artifact_extractor import extract_artifacts
from elowen.analysis.communication_analyzer import build_communication_network, summarize_timeline
from elowen.analysis.correlation_engine import correlate_with_existing
from elowen.analysis.findings_manager import FindingsManager
from elowen.analysis.multimedia_analyzer import analyze_media
from elowen.analysis.multimedia_analyzer import create_safe_preview
from elowen.analysis.media_pipeline import decode_audio_for_playback, decode_video_for_playback
from elowen.analysis.pattern_detector import RULES, detect_findings
from elowen.analysis.vcard_parser import parse_vcards
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.audit_manager import AuditManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.integrity import calculate_hashes
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.database.intelligence_schema import initialize_intelligence_database
from elowen.parsers.whatsapp_zip import read_whatsapp_zip


ENGINE_VERSION = "1.7.0"
RESULT_HASH_VERSION = "EIE_CANONICAL_JSON_SHA256_V2"
MAX_KEYWORDS = 100
MAX_KEYWORD_CHARS = 128
MAX_DERIVED_ANALYSIS_BYTES = 64 * 1024 * 1024
MAX_DERIVED_ANALYSIS_COUNT = 256


class IntelligenceEngine:
    def __init__(self, db_path, evidence_dir, work_copy_dir):
        self.db_path = Path(db_path)
        self.evidence_manager = EvidenceManager(self.db_path, evidence_dir)
        self.work_copies = WorkCopyManager(self.db_path, evidence_dir, work_copy_dir)
        self.analysis_manager = AnalysisManager(self.db_path, evidence_dir, work_copy_dir)
        self.audit = AuditManager(self.db_path)
        self.findings = FindingsManager(self.db_path)
        initialize_intelligence_database(self.db_path)

    def run(self, analysis_id, *, actor, configuration=None, progress=None, cancel_event=None):
        actor = _actor(actor)
        config = _configuration(configuration or {})
        canonical = _canonical(config)
        config_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with closing(get_connection(self.db_path)) as connection:
            analysis = connection.execute("SELECT * FROM analysis_runs WHERE id=?", (analysis_id,)).fetchone()
        if not analysis or analysis["status"] != "COMPLETED":
            raise ValueError("Intelligence requires one completed WhatsApp analysis.")
        # A cached result is still tied to a verified source copy. Never return a
        # previous result before checking that the current working copy matches.
        provenance = self.analysis_manager.verify_analysis_provenance(analysis_id, actor=actor)
        if not provenance["verified"]:
            raise ValueError("Source provenance validation failed; intelligence processing was stopped.")
        cached = self._completed_run(analysis_id, config_hash)
        if cached:
            result = json.loads(cached["summary_json"])
            result.update({"intelligence_run_id": cached["id"], "status": "COMPLETED",
                           "result_sha256": cached["result_sha256"], "cached": True})
            return result
        run_id = uuid.uuid4().hex
        now = _now()
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""INSERT INTO intelligence_runs
                (id,case_id,analysis_id,evidence_id,config_sha256,config_json,engine_version,
                 started_at_utc,status,summary_json,result_hash_version) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, analysis["case_id"], analysis_id, analysis["evidence_id"], config_hash,
                 canonical, ENGINE_VERSION, now, "RUNNING", "{}", RESULT_HASH_VERSION))
            self.audit.append_event(connection, "INTELLIGENCE_STARTED", actor, "SUCCESS",
                analysis["case_id"], analysis["evidence_id"],
                {"intelligence_run_id": run_id, "analysis_id": analysis_id,
                 "engine_version": ENGINE_VERSION, "result_hash_version": RESULT_HASH_VERSION,
                 "configuration_sha256": config_hash})
        try:
            self._checkpoint(cancel_event, progress, 5, "Checking source provenance")
            self._checkpoint(cancel_event, progress, 15, "Loading one analysis and its case-scoped records")
            messages, attachments, warnings, participants, conversations, missing_references = self._load_analysis(analysis_id)
            if config["conversation_id"] is not None:
                with closing(get_connection(self.db_path)) as connection:
                    selected_conversation = connection.execute("SELECT source_name FROM conversations WHERE id=? AND analysis_id=?",
                                                (config["conversation_id"], analysis_id)).fetchone()
                if not selected_conversation:
                    raise ValueError("Selected conversation does not belong to the selected analysis.")
                messages = [message for message in messages if message["conversation_id"] == config["conversation_id"]]
                conversation_attachments = []
                for item in attachments:
                    selected_references=[reference for reference in item.get("message_references", [])
                        if reference.get("conversation_id")==config["conversation_id"]]
                    legacy_direct_link=(item.get("conversation_id")==config["conversation_id"]
                        and not item.get("message_references"))
                    if selected_references or legacy_direct_link:
                        conversation_attachments.append({**item,"message_references":selected_references})
                attachments=conversation_attachments
                missing_references=[item for item in missing_references
                    if item.get("conversation_id")==config["conversation_id"]]
                participants = [item for item in participants if item["conversation_id"] == config["conversation_id"]]
                conversations = [item for item in conversations if item["id"] == config["conversation_id"]]
                warnings = [warning for warning in warnings
                    if warning.get("source_name") == selected_conversation["source_name"]]
            if config["start_local_date"] or config["end_local_date"]:
                # Parser warnings have source lines but no trustworthy timestamp;
                # do not attribute them to a date-filtered EIE subset.
                warnings = []
            messages = _filter_period(messages, config["start_local_date"], config["end_local_date"])
            if config["start_local_date"] or config["end_local_date"]:
                scoped_message_ids = {message["id"] for message in messages}
                missing_references=[item for item in missing_references
                    if item.get("message_id") in scoped_message_ids]
                date_scoped = []
                for item in attachments:
                    selected_references = [reference for reference in item.get("message_references", [])
                                           if reference.get("message_id") in scoped_message_ids]
                    if item.get("message_id") in scoped_message_ids or selected_references:
                        date_scoped.append({**item, "message_references": selected_references})
                attachments = date_scoped
            artifacts = extract_artifacts(messages, config["keywords"])
            for artifact in artifacts:
                artifact["evidence_id"] = analysis["evidence_id"]
                artifact["id"] = _stable_id(run_id, artifact)
            self._checkpoint(cancel_event, progress, 35, "Analyzing bounded multimedia payloads")
            media_results = self._analyze_run_media(analysis, attachments, config)
            multimedia_inventory = self._multimedia_inventory(
                analysis_id, messages, attachments, media_results)
            for media in media_results:
                gps = media["metadata"].get("gps_coordinates")
                if gps:
                    generated = {"rule_id": "EXIF_GPS_COORDINATE", "rule_version": "1.0",
                        "artifact_type": "EXIF_GPS_COORDINATE", "value_original": json.dumps(gps, sort_keys=True),
                        "value_normalized": f"{gps['latitude']:.8f},{gps['longitude']:.8f}",
                        "validation_status": gps["basis"], "message_id": media.get("message_id"),
                        "source_reference_id": media.get("source_reference_id"), "evidence_id": analysis["evidence_id"],
                        "start_offset": None, "end_offset": None,
                        "detail": {"attachment_id": media["attachment_id"], "metadata_is_unverified": True}}
                    generated["id"] = _stable_id(run_id, generated)
                    artifacts.append(generated)
            self._checkpoint(cancel_event, progress, 55, "Correlating exact artifacts within this case")
            verified_prior_ids, skipped_prior_count = self._verified_prior_analyses(
                analysis["case_id"], analysis_id, actor)
            evidence_hashes = self._case_evidence_hashes(
                analysis["case_id"], [analysis_id, *verified_prior_ids])
            existing_artifacts = self._existing_case_artifacts(analysis["case_id"], analysis_id, verified_prior_ids)
            cross_matches = correlate_with_existing(artifacts, existing_artifacts)
            duplicate_rows = self._case_attachment_digests(
                analysis["case_id"], analysis_id, verified_prior_ids)
            candidates = detect_findings(messages, attachments, warnings, media_results, artifacts,
                duplicate_rows=duplicate_rows, cross_artifacts=cross_matches,
                min_messages_per_hour=config["min_messages_per_hour"],
                perceptual_distance_threshold=config["perceptual_distance_threshold"],
                timezone_name=json.loads(analysis["configuration_json"]).get("timezone"),
                missing_references=missing_references,
                participant_names={item["id"]: item["name"] for item in participants})
            active = set(config["active_rules"])
            candidates = [candidate for candidate in candidates if candidate["rule_id"] in active]
            network = build_communication_network(participants, conversations, messages)
            timeline = summarize_timeline(messages, attachments, candidates,
                                          participants=participants, conversations=conversations)
            self._checkpoint(cancel_event, progress, 80, "Rechecking source provenance before persistence")
            final_provenance = self.analysis_manager.verify_analysis_provenance(analysis_id, actor=actor)
            if not final_provenance["verified"]:
                raise ValueError("Source changed or failed its final provenance check; derived results were not persisted.")
            summary = {"analysis_id": analysis_id, "intelligence_run_id": run_id,
                       "engine_version": ENGINE_VERSION, "result_hash_version": RESULT_HASH_VERSION,
                       "artifact_count": len(artifacts),
                       "multimedia_count": len(media_results),
                       "multimedia_inventory": multimedia_inventory,
                       "multimedia_derived_artifact_count": sum(len(item.get("derived_artifacts", [])) for item in media_results),
                       "candidate_count": len(candidates),
                       "verified_prior_analysis_count": len(verified_prior_ids),
                       "skipped_unverified_prior_analysis_count": skipped_prior_count,
                       "network": network, "timeline": timeline,
                       "limitations": ["Automated results are candidate observations, not proof of identity, intent, crime or guilt.",
                           "Group edges are participant-to-conversation; no direct member-to-member edge is inferred.",
                           "Local timestamps are not UTC unless explicitly normalized by the source analysis."]}
            selected_conversation = next((item for item in conversations
                if item["id"] == config["conversation_id"]), None) if config["conversation_id"] else None
            stable_config = {**config, "conversation_id": ({key: selected_conversation[key]
                for key in ("source_name", "title", "conversation_type")} if selected_conversation else None)}
            source_hashes = json.loads(analysis["source_hashes_json"])
            source_analysis_configuration = json.loads(analysis["configuration_json"])
            message_provenance = {item["id"]: {"source_name": item.get("source_name"),
                "line_start": item.get("line_start"), "line_end": item.get("line_end")} for item in messages}
            result_hash = _result_sha256(_hashable_summary(
                summary, candidates, artifacts, media_results, stable_config, source_hashes["sha256"],
                source_analysis_configuration, evidence_hashes, message_provenance,
                current_evidence_id=analysis["evidence_id"]))
            self._persist(analysis, run_id, actor, artifacts, media_results, candidates, summary, result_hash)
            self._checkpoint(cancel_event, progress, 100, "Intelligent analysis completed")
            summary.update({"status": "COMPLETED", "result_sha256": result_hash, "cached": False})
            return summary
        except Exception as error:
            with closing(get_connection(self.db_path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("UPDATE intelligence_runs SET status='FAILED',completed_at_utc=? WHERE id=?",
                                   (_now(), run_id))
                self.audit.append_event(connection, "INTELLIGENCE_FAILED", actor, "FAILURE",
                    analysis["case_id"], analysis["evidence_id"],
                    {"intelligence_run_id": run_id, "analysis_id": analysis_id,
                     "error_type": type(error).__name__})
            raise

    def import_vcard(self, evidence_id, work_copy_id, *, actor):
        """Parse one verified VCF evidence copy, retaining exact line provenance."""
        actor = _actor(actor)
        evidence = self.evidence_manager.get_evidence(evidence_id)
        copy = self.work_copies.get_work_copy(work_copy_id)
        if not evidence or not copy or copy["evidence_id"] != evidence_id or copy["case_id"] != evidence["case_id"]:
            raise ValueError("Evidence and working copy do not match.")
        if Path(copy["filename"]).suffix.casefold() != ".vcf":
            raise ValueError("Only VCF evidence can be imported as contacts.")
        preserved = self.evidence_manager.verify_evidence(evidence_id, actor=actor)
        working = self.work_copies.verify_work_copy(work_copy_id)
        expected = {key: evidence[key] for key in ("md5", "sha1", "sha256")}
        if not preserved["verified"] or not working["verified"] or working["calculated"] != expected:
            raise ValueError("Preserved evidence or working-copy integrity check failed.")
        path = self.work_copies.get_work_copy_path(work_copy_id)
        before = calculate_hashes(path)
        data = path.read_bytes()
        contacts = parse_vcards(data)
        if calculate_hashes(path) != before or before != expected:
            raise ValueError("The VCF working copy changed during parsing.")
        now = _now()
        import_id = uuid.uuid4().hex
        with closing(get_connection(self.db_path)) as connection, connection:
            prior = connection.execute("SELECT id FROM vcard_imports WHERE evidence_id=? AND source_sha256=?",
                                       (evidence_id, before["sha256"])).fetchone()
            if prior:
                return {"import_id": prior["id"], "contact_count": connection.execute(
                    "SELECT COUNT(*) FROM vcard_contacts WHERE import_id=?", (prior["id"],)).fetchone()[0],
                    "cached": True}
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT INTO vcard_imports VALUES (?,?,?,?,?,?,?)",
                (import_id, evidence["case_id"], evidence_id, work_copy_id, now, before["sha256"], len(contacts)))
            for index, card in enumerate(contacts, 1):
                connection.execute("INSERT INTO vcard_contacts VALUES (?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, import_id, index, card.get("name_declared"),
                     json.dumps(card["phones"], ensure_ascii=False), json.dumps(card["emails"], ensure_ascii=False),
                     json.dumps(card["identifiers"], ensure_ascii=False), card["start"], card["end"]))
            self.audit.append_event(connection, "VCARD_IMPORTED", actor, "SUCCESS", evidence["case_id"], evidence_id,
                {"vcard_import_id": import_id, "record_count": len(contacts), "source_sha256": before["sha256"]})
        return {"import_id": import_id, "contact_count": len(contacts), "cached": False}

    def list_runs(self, case_id):
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM intelligence_runs WHERE case_id=? ORDER BY started_at_utc DESC", (case_id,))]

    def preview_attachment(self, intelligence_run_id, attachment_id, *, actor):
        """Create an in-memory bounded thumbnail after full provenance verification."""
        actor = _actor(actor)
        with closing(get_connection(self.db_path)) as connection:
            intel_run = connection.execute("SELECT * FROM intelligence_runs WHERE id=? AND status='COMPLETED'",
                                           (intelligence_run_id,)).fetchone()
            attachment = connection.execute("SELECT * FROM attachments WHERE id=? AND analysis_id=?",
                (attachment_id, intel_run["analysis_id"] if intel_run else "")).fetchone()
            analysis = connection.execute("SELECT * FROM analysis_runs WHERE id=?",
                (intel_run["analysis_id"] if intel_run else "",)).fetchone()
        if not intel_run or not attachment or attachment["media_type"] != "IMAGE":
            raise ValueError("Only an image attached to the selected intelligence run can be previewed.")
        provenance = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not provenance["verified"]:
            raise ValueError("Image provenance verification failed; preview was stopped.")
        path = self.work_copies.get_work_copy_path(analysis["work_copy_id"])
        package = read_whatsapp_zip(path.read_bytes(), include_attachment_data=True)
        member = next((item for item in package["attachments"]
                       if item["name"].casefold() == attachment["original_name"].casefold()
                       and item["sha256"] == attachment["sha256"]), None)
        if not member or not member.get("payload"):
            raise ValueError("Verified image bytes were not found in the source archive.")
        preview = create_safe_preview(member["payload"])
        final_check = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not final_check["verified"]:
            raise ValueError("Image provenance failed the post-preview verification.")
        return {"png": preview, "filename": attachment["original_name"],
                "notice": "Preview is a bounded derivative of hash-verified image bytes; EXIF is not authenticated."}

    def decode_audio_attachment(self, intelligence_run_id, attachment_id, *, actor,
                                sample_rate=48_000, channels=2, sample_format="s16"):
        """Decode verified audio to bounded PCM for explicit, user-initiated local playback."""
        actor = _actor(actor)
        with closing(get_connection(self.db_path)) as connection:
            intel_run = connection.execute("SELECT * FROM intelligence_runs WHERE id=? AND status='COMPLETED'",
                                           (intelligence_run_id,)).fetchone()
            attachment = connection.execute("SELECT * FROM attachments WHERE id=? AND analysis_id=?",
                (attachment_id, intel_run["analysis_id"] if intel_run else "")).fetchone()
            analysis = connection.execute("SELECT * FROM analysis_runs WHERE id=?",
                (intel_run["analysis_id"] if intel_run else "",)).fetchone()
        if not intel_run or not attachment or attachment["media_type"] != "AUDIO":
            raise ValueError("Only audio attached to the selected completed intelligence run can be played.")
        initial = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not initial["verified"]:
            raise ValueError("Audio source provenance verification failed; playback was stopped.")
        path = self.work_copies.get_work_copy_path(analysis["work_copy_id"])
        package = read_whatsapp_zip(path.read_bytes(), include_attachment_data=True)
        member = next((item for item in package["attachments"]
                       if item["name"].casefold() == attachment["original_name"].casefold()
                       and item["sha256"] == attachment["sha256"]), None)
        if not member or not member.get("payload") or hashlib.sha256(member["payload"]).hexdigest() != attachment["sha256"]:
            raise ValueError("Verified audio bytes were not found in the work copy.")
        decoded = decode_audio_for_playback(member["payload"], sample_rate=sample_rate,
            channels=channels, sample_format=sample_format)
        final = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not final["verified"]:
            raise ValueError("Audio source provenance failed its post-decode check; playback was stopped.")
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self.audit.append_event(connection, "MEDIA_AUDIO_DECODED_FOR_PLAYBACK", actor, "SUCCESS",
                analysis["case_id"], analysis["evidence_id"],
                {"intelligence_run_id": intel_run["id"], "analysis_id": analysis["id"],
                 "attachment_id": attachment_id, "media_sha256": attachment["sha256"],
                 "sample_rate_hz": decoded["sample_rate_hz"], "channels": decoded["channels"],
                 "sample_format": decoded["sample_format"],
                 "duration_seconds": decoded["duration_seconds"], "decoder": "PyAV"})
        return decoded

    def decode_video_attachment(self, intelligence_run_id, attachment_id, *, actor,
                                sample_rate=48_000, channels=2, sample_format="s16"):
        """Decode bounded complete video frames and timestamp-aligned PCM from a verified copy."""
        actor = _actor(actor)
        intel_run, attachment, analysis, payload = self._verified_attachment_payload(
            intelligence_run_id, attachment_id, expected_type="VIDEO", actor=actor)
        decoded = decode_video_for_playback(payload, audio_sample_rate=sample_rate,
            audio_channels=channels, audio_sample_format=sample_format)
        final = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not final["verified"]:
            raise ValueError("Video source provenance failed its post-decode check; playback was stopped.")
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self.audit.append_event(connection, "MEDIA_VIDEO_DECODED_FOR_PLAYBACK", actor, "SUCCESS",
                analysis["case_id"], analysis["evidence_id"],
                {"intelligence_run_id": intel_run["id"], "analysis_id": analysis["id"],
                 "attachment_id": attachment_id, "media_sha256": attachment["sha256"],
                 "frame_count": decoded["frame_count"], "duration_seconds": decoded["duration_seconds"],
                 "decoder": "PyAV", "sample_interval_seconds": decoded["sample_interval_seconds"],
                 "audio_stream_present": decoded["audio_stream_present"],
                 "audio_codec": decoded["audio_codec"],
                 "audio_playback_synchronized": decoded["audio_playback_synchronized"],
                 "audio_start_offset_seconds": decoded["audio_start_offset_seconds"],
                 "truncated": decoded["truncated"], "total_output_bytes": decoded["total_output_bytes"]})
        decoded.update({"attachment_id": attachment_id, "filename": attachment["original_name"],
                        "media_sha256": attachment["sha256"]})
        return decoded

    def record_video_frame_export(self, intelligence_run_id, attachment_id, *, actor,
                                  source_sha256, frame_sha256, timestamp_seconds):
        """Audit a user-exported current video frame without storing its path or contents."""
        actor = _actor(actor)
        intel_run, attachment, analysis, _ = self._verified_attachment_payload(
            intelligence_run_id, attachment_id, expected_type="VIDEO", actor=actor)
        if source_sha256 != attachment["sha256"] or len(frame_sha256) != 64:
            raise ValueError("Exported video frame provenance is invalid.")
        final = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not final["verified"]:
            raise ValueError("Video source provenance failed after frame export.")
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            self.audit.append_event(connection, "MEDIA_VIDEO_FRAME_EXPORTED", actor, "SUCCESS",
                analysis["case_id"], analysis["evidence_id"],
                {"intelligence_run_id": intel_run["id"], "analysis_id": analysis["id"],
                 "attachment_id": attachment_id, "media_sha256": source_sha256,
                 "frame_sha256": frame_sha256, "timestamp_seconds": float(timestamp_seconds)})
        return True

    def _verified_attachment_payload(self, intelligence_run_id, attachment_id, *, expected_type, actor):
        with closing(get_connection(self.db_path)) as connection:
            intel_run = connection.execute("SELECT * FROM intelligence_runs WHERE id=? AND status='COMPLETED'",
                (intelligence_run_id,)).fetchone()
            attachment = connection.execute("SELECT * FROM attachments WHERE id=? AND analysis_id=?",
                (attachment_id, intel_run["analysis_id"] if intel_run else "")).fetchone()
            analysis = connection.execute("SELECT * FROM analysis_runs WHERE id=?",
                (intel_run["analysis_id"] if intel_run else "",)).fetchone()
        if not intel_run or not attachment or attachment["media_type"] != expected_type:
            raise ValueError(f"Only {expected_type.lower()} attached to the selected completed run can be used.")
        provenance = self.analysis_manager.verify_analysis_provenance(analysis["id"], actor=actor)
        if not provenance["verified"]:
            raise ValueError("Media source provenance verification failed.")
        path = self.work_copies.get_work_copy_path(analysis["work_copy_id"])
        package = read_whatsapp_zip(path.read_bytes(), include_attachment_data=True)
        member = next((item for item in package["attachments"]
            if item["name"].casefold() == attachment["original_name"].casefold()
            and item["sha256"] == attachment["sha256"]), None)
        if (not member or not member.get("payload") or
                hashlib.sha256(member["payload"]).hexdigest() != attachment["sha256"]):
            raise ValueError("Verified media bytes were not found in the work copy.")
        return intel_run, attachment, analysis, member["payload"]

    def case_contact_correlations(self, case_id, analysis_id):
        """Exact telephone-string correlations only; never merge contact identities."""
        with closing(get_connection(self.db_path)) as connection:
            participants = connection.execute("SELECT id,name,phone FROM participants WHERE analysis_id=?", (analysis_id,)).fetchall()
            imports = connection.execute("SELECT id,evidence_id FROM vcard_imports WHERE case_id=?", (case_id,)).fetchall()
            contacts = []
            for imported in imports:
                contacts.extend((dict(row), imported["evidence_id"]) for row in connection.execute(
                    "SELECT * FROM vcard_contacts WHERE import_id=?", (imported["id"],)))
        output = []
        for participant in participants:
            participant_phone = _phone_key(participant["phone"])
            for contact, evidence_id in contacts:
                contact_phones = json.loads(contact["phones_json"])
                for phone in contact_phones:
                    contact_phone = _phone_key(phone)
                    if not participant_phone or not contact_phone or _phone_digits(participant_phone) != _phone_digits(contact_phone):
                        continue
                    status = "EXACT_PHONE_FORMAT" if participant_phone == contact_phone else "POSSIBLE_COUNTRY_PREFIX"
                    output.append({"participant_id": participant["id"], "observed_label": participant["name"],
                        "contact_id": contact["id"], "contact_name_declared": contact["name_declared"],
                        "evidence_id": evidence_id, "match": status,
                        "interpretation": "Phone-number comparison only; it does not authenticate the contact or participant identity."})
        participant_counts = {}
        contact_counts = {}
        for match in output:
            participant_counts[match["participant_id"]] = participant_counts.get(match["participant_id"], 0) + 1
            contact_counts[match["contact_id"]] = contact_counts.get(match["contact_id"], 0) + 1
        for match in output:
            if participant_counts[match["participant_id"]] > 1 or contact_counts[match["contact_id"]] > 1:
                match["match"] = "AMBIGUOUS_MULTIPLE_MATCHES"
                match["interpretation"] = "The same number maps to multiple contact or participant records; review manually. No identities are merged."
        return output

    def _load_analysis(self, analysis_id):
        with closing(get_connection(self.db_path)) as connection:
            messages = [dict(row) for row in connection.execute("""SELECT m.*,s.source_name AS source_name
                FROM messages m LEFT JOIN source_references s ON s.id=m.source_reference_id
                WHERE m.analysis_id=? ORDER BY m.rowid""", (analysis_id,))]
            attachments = [dict(row) for row in connection.execute(
                "SELECT a.*,r.evidence_id FROM attachments a JOIN analysis_runs r ON r.id=a.analysis_id WHERE a.analysis_id=? ORDER BY a.rowid", (analysis_id,))]
            references = [dict(row) for row in connection.execute("""SELECT x.reference_id,x.attachment_id,x.conversation_id,
                    x.message_id,x.source_reference_id,x.referenced_name,x.match_status,x.candidate_count,
                    x.source_start_offset,x.source_end_offset,x.normalized_name,x.matched_member_name,
                    m.line_start,m.line_end,s.source_name,r.evidence_id
                FROM attachment_message_references x
                JOIN messages m ON m.id=x.message_id
                JOIN analysis_runs r ON r.id=x.analysis_id
                LEFT JOIN source_references s ON s.id=x.source_reference_id
                WHERE x.analysis_id=?
                ORDER BY s.source_name,m.line_start,m.line_end,x.referenced_name,x.id""", (analysis_id,))]
            references_by_attachment = {}
            for reference in references:
                if reference["attachment_id"] is not None:
                    references_by_attachment.setdefault(reference["attachment_id"], []).append(reference)
            for attachment in attachments:
                attachment["message_references"] = references_by_attachment.get(attachment["id"], [])
            missing_references = [reference for reference in references
                if reference["attachment_id"] is None and reference["match_status"] == "REFERENCED_MISSING"]
            warnings = [dict(row) for row in connection.execute("""SELECT w.*,s.source_name,s.source_sha256
                FROM parser_warnings w LEFT JOIN source_references s ON s.id=w.source_reference_id
                WHERE w.analysis_id=? ORDER BY s.source_name,w.line_start,w.id""", (analysis_id,))]
            participants = [dict(row) for row in connection.execute("SELECT * FROM participants WHERE analysis_id=? ORDER BY rowid", (analysis_id,))]
            conversations = [dict(row) for row in connection.execute(
                "SELECT id,analysis_id,title,conversation_type,classification_basis,source_name FROM conversations WHERE analysis_id=? ORDER BY rowid", (analysis_id,))]
        return messages, attachments, warnings, participants, conversations, missing_references

    def _analyze_run_media(self, analysis, attachments, config):
        media_rows = [item for item in attachments if item["media_type"] in {"IMAGE", "AUDIO", "VIDEO"}]
        if not media_rows or not config["analyze_multimedia"] or analysis["parser"] != "whatsapp_zip":
            return []
        copy_path = self.work_copies.get_work_copy_path(analysis["work_copy_id"])
        data = copy_path.read_bytes()
        package = read_whatsapp_zip(data, include_attachment_data=True)
        payloads = {(item["name"].casefold(), item["sha256"]): item["payload"] for item in package["attachments"] if "payload" in item}
        output = []
        derived_bytes = 0
        derived_count = 0
        for row in media_rows:
            key = (row["original_name"].casefold(), row.get("sha256"))
            payload = payloads.get(key)
            if payload is None:
                output.append({"attachment_id": row["id"], "evidence_id": row["evidence_id"],
                    "message_id": row.get("message_id"), "source_reference_id": row.get("source_reference_id"),
                    "message_references": row.get("message_references", []),
                    "filename": row["original_name"], "format_detected": "UNKNOWN", "extension_declared": Path(row["original_name"]).suffix,
                    "status": "PROVENANCE_MISMATCH", "metadata": {}, "tools": {},
                    "reference_hashes": {key: row.get(key) for key in ("md5", "sha1", "sha256")},
                    "warnings": ["No payload matched the persisted name and SHA-256 reference."]})
                continue
            result = analyze_media(payload, row["original_name"],
                                   allow_external_tools=config["allow_external_tools"])
            accepted = []
            for derivative in result.get("derived_artifacts", []):
                size = len(derivative.get("payload", b""))
                if (derived_count >= MAX_DERIVED_ANALYSIS_COUNT or
                        derived_bytes + size > MAX_DERIVED_ANALYSIS_BYTES):
                    result["warnings"].append("Run-wide derived-media output cap reached; remaining visual derivatives were omitted.")
                    continue
                accepted.append(derivative); derived_count += 1; derived_bytes += size
            result["derived_artifacts"] = accepted
            output.append({"attachment_id": row["id"], "evidence_id": row["evidence_id"],
                "message_id": row.get("message_id"), "source_reference_id": row.get("source_reference_id"),
                "message_references": row.get("message_references", []),
                "filename": row["original_name"],
                "reference_hashes": {key: row.get(key) for key in ("md5", "sha1", "sha256")}, **result})
        return output

    def _multimedia_inventory(self, analysis_id, messages, attachments, media_results):
        message_ids = [item["id"] for item in messages]
        with closing(get_connection(self.db_path)) as connection:
            physical_total = connection.execute("""SELECT COUNT(*) FROM attachments
                WHERE analysis_id=? AND sha256 IS NOT NULL AND media_type IN ('IMAGE','AUDIO','VIDEO')""",
                (analysis_id,)).fetchone()[0]
            relation_rows = []
            missing_legacy = 0
            if message_ids:
                placeholders = ",".join("?" for _ in message_ids)
                relation_query = ("SELECT reference_id,match_status FROM attachment_message_references "
                    "WHERE analysis_id=? AND message_id IN (" + placeholders + ")")
                relation_rows = [dict(row) for row in connection.execute(
                    relation_query, (analysis_id, *message_ids))]
                missing_query = ("SELECT COUNT(*) FROM attachments WHERE analysis_id=? AND message_id IN (" +
                    placeholders + ") AND availability='REFERENCED_MISSING'")
                missing_legacy = connection.execute(
                    missing_query, (analysis_id, *message_ids)).fetchone()[0]
        distinct = {}
        for row in relation_rows:
            distinct.setdefault(row["reference_id"], row["match_status"])
        statuses = list(distinct.values())
        readable = sum(item.get("status") == "READABLE" for item in media_results)
        limited = sum(item.get("status") == "LIMIT_EXCEEDED" for item in media_results)
        errors = sum(item.get("status") not in {"READABLE", "LIMIT_EXCEEDED"} for item in media_results)
        omitted = sum(item["message_type"] == "MEDIA_OMITTED" for item in messages)
        return {
            "physical_multimedia_files_in_analysis": int(physical_total),
            "physical_multimedia_files_in_scope": len({item["id"] for item in attachments
                if item.get("sha256") and item.get("media_type") in {"IMAGE", "AUDIO", "VIDEO"}}),
            "message_references_in_scope": len(distinct) + int(missing_legacy),
            "exact_associations_in_scope": sum(status == "EXACT_NAME_MATCH" for status in statuses),
            "ambiguous_associations_in_scope": sum(status == "AMBIGUOUS_MATCH" for status in statuses),
            "missing_references_in_scope": sum(status == "REFERENCED_MISSING" for status in statuses) + int(missing_legacy),
            "omitted_markers_in_scope": int(omitted),
            "files_processed": len(media_results),
            "files_readable": int(readable),
            "files_limited": int(limited),
            "analysis_errors": int(errors),
        }

    def _verified_prior_analyses(self, case_id, analysis_id, actor):
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute("SELECT id FROM analysis_runs WHERE case_id=? AND id<>? AND status='COMPLETED' ORDER BY id",
                                      (case_id, analysis_id)).fetchall()
        verified = []
        skipped = 0
        for row in rows:
            try:
                result = self.analysis_manager.verify_analysis_provenance(row["id"], actor=actor)
            except (OSError, ValueError, KeyError):
                skipped += 1
                continue
            if result["verified"]:
                verified.append(row["id"])
            else:
                skipped += 1
        return verified, skipped

    def _existing_case_artifacts(self, case_id, analysis_id, verified_prior_ids):
        if not verified_prior_ids:
            return []
        placeholders = ",".join("?" for _ in verified_prior_ids)
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute("""SELECT a.* FROM intelligence_artifacts a
                JOIN intelligence_runs ir ON ir.id=a.intelligence_run_id
                WHERE a.case_id=? AND a.analysis_id IN (""" + placeholders + ") AND a.analysis_id<>? AND ir.status='COMPLETED' "
                "ORDER BY a.artifact_type,a.value_normalized,a.id", (case_id, *verified_prior_ids, analysis_id))]

    def _case_attachment_digests(self, case_id, analysis_id, verified_prior_ids):
        analysis_ids = [analysis_id, *verified_prior_ids]
        placeholders = ",".join("?" for _ in analysis_ids)
        with closing(get_connection(self.db_path)) as connection:
            rows = [dict(row) for row in connection.execute("""SELECT r.id AS analysis_id,r.evidence_id,
                    a.original_name,a.message_id,a.sha256,m.line_start,m.line_end,m.timestamp_local,m.text_original
                FROM attachments a JOIN analysis_runs r ON r.id=a.analysis_id
                LEFT JOIN messages m ON m.id=a.message_id
                WHERE r.case_id=? AND r.id IN (""" + placeholders + ") AND a.sha256 IS NOT NULL AND r.status='COMPLETED' "
                "ORDER BY r.evidence_id,a.original_name,a.sha256,"
                "CASE WHEN r.id=? THEN 0 ELSE 1 END,"
                "COALESCE(m.line_start,2147483647),COALESCE(m.line_end,2147483647),"
                "COALESCE(m.timestamp_local,''),COALESCE(m.text_original,'')",
                (case_id, *analysis_ids, analysis_id))]
        grouped = {}
        for row in rows:
            key = (row["evidence_id"], row["original_name"], row["sha256"])
            item = grouped.setdefault(key, {field: row[field] for field in
                ("evidence_id", "original_name", "sha256")})
            # Finding links and timeline events must resolve against the currently
            # analyzed run. Historical rows still contribute evidence-level context,
            # but their random message IDs cannot stand in for current provenance.
            if row["analysis_id"] == analysis_id and "message_id" not in item:
                item["message_id"] = row["message_id"]
        return [grouped[key] for key in sorted(grouped)]

    def _case_evidence_hashes(self, case_id, analysis_ids):
        if not analysis_ids:
            return {}
        placeholders = ",".join("?" for _ in analysis_ids)
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute("""SELECT DISTINCT e.id,e.sha256 FROM evidences e
                JOIN analysis_runs a ON a.evidence_id=e.id
                WHERE a.case_id=? AND a.id IN (""" + placeholders + ") ORDER BY e.sha256,e.id",
                (case_id, *analysis_ids)).fetchall()
        return {row["id"]: row["sha256"] for row in rows}

    def _completed_run(self, analysis_id, config_hash):
        with closing(get_connection(self.db_path)) as connection:
            return connection.execute("""SELECT * FROM intelligence_runs WHERE analysis_id=?
                AND config_sha256=? AND result_hash_version=? AND engine_version=? AND status='COMPLETED'
                ORDER BY completed_at_utc DESC LIMIT 1""",
                (analysis_id, config_hash, RESULT_HASH_VERSION, ENGINE_VERSION)).fetchone()

    def _persist(self, analysis, run_id, actor, artifacts, media_results, candidates, summary, result_hash):
        now = _now()
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            for artifact in artifacts:
                connection.execute("""INSERT INTO intelligence_artifacts
                    (id,intelligence_run_id,case_id,evidence_id,analysis_id,rule_id,rule_version,
                     artifact_type,value_original,value_normalized,source_reference_id,message_id,
                     start_offset,end_offset,validation_status,detail_json,processed_at_utc,warnings_json,limitations)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (artifact["id"], run_id, analysis["case_id"], analysis["evidence_id"], analysis["id"],
                     artifact["rule_id"], artifact["rule_version"], artifact["artifact_type"],
                     artifact["value_original"][:4096], artifact.get("value_normalized"),
                     artifact.get("source_reference_id"), artifact.get("message_id"),
                     artifact.get("start_offset"), artifact.get("end_offset"), artifact["validation_status"],
                     _canonical(artifact.get("detail", {})), now,
                     _canonical(artifact.get("warnings", [])),
                     "Automated candidate; does not authenticate identity, authorship, intent, crime or guilt."))
            for media in media_results:
                metadata = {**media["metadata"], "tools": media.get("tools", {}),
                            "reference_hashes": media.get("reference_hashes", {}),
                            "message_references": [{key: reference.get(key) for key in
                                ("reference_id", "source_reference_id", "conversation_id", "message_id",
                                 "source_name", "line_start", "line_end", "referenced_name", "normalized_name",
                                 "source_start_offset", "source_end_offset", "matched_member_name",
                                 "match_status", "candidate_count")}
                                for reference in media.get("message_references", [])]}
                connection.execute("INSERT INTO multimedia_results VALUES (?,?,?,?,?,?,?,?)",
                    (_stable_id(run_id, {"attachment_id": media["attachment_id"]}), run_id,
                     media["attachment_id"], media["format_detected"], str(media["extension_declared"]),
                     media["status"], _canonical(metadata), _canonical(media["warnings"])))
                for derived in media.get("derived_artifacts", []):
                    payload = derived.get("payload", b"")
                    payload_hash = hashlib.sha256(payload).hexdigest()
                    source_hash = media.get("reference_hashes", {}).get("sha256")
                    if (not source_hash or payload_hash != derived.get("sha256") or
                            len(payload) > 2 * 1024 * 1024 or not payload.startswith(b"\x89PNG\r\n\x1a\n")):
                        raise ValueError("Multimedia derivative failed size, type or digest validation.")
                    artifact_id = hashlib.sha256((run_id + _canonical({"attachment_id": media["attachment_id"],
                        "artifact_type": derived["artifact_type"], "sequence": derived["sequence"]})).encode()).hexdigest()[:32]
                    connection.execute("""INSERT INTO multimedia_derived_artifacts
                        (id,intelligence_run_id,attachment_id,artifact_type,sequence,timestamp_seconds,
                         media_sha256,payload_sha256,mime_type,payload,metadata_json,created_at_utc)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (artifact_id, run_id, media["attachment_id"], derived["artifact_type"],
                         derived["sequence"], derived.get("timestamp_seconds"), source_hash,
                         payload_hash, derived["mime_type"], payload,
                         _canonical(derived.get("metadata", {})), now))
            for candidate in candidates:
                FindingsManager.persist_candidate(connection, analysis["case_id"], analysis["evidence_id"],
                    analysis["id"], run_id, actor, candidate, now)
            serialized = _canonical(summary)
            connection.execute("UPDATE intelligence_runs SET status='COMPLETED',completed_at_utc=?,result_sha256=?,summary_json=? WHERE id=?",
                               (now, result_hash, serialized, run_id))
            self.audit.append_event(connection, "INTELLIGENCE_COMPLETED", actor, "SUCCESS",
                analysis["case_id"], analysis["evidence_id"],
                {"intelligence_run_id": run_id, "analysis_id": analysis["id"],
                 "artifact_count": len(artifacts), "multimedia_count": len(media_results),
                 "multimedia_derived_artifact_count": sum(len(item.get("derived_artifacts", [])) for item in media_results),
                 "candidate_count": len(candidates), "result_sha256": result_hash,
                 "result_hash_version": RESULT_HASH_VERSION,
                 "configuration_sha256": hashlib.sha256(_canonical(json.loads(connection.execute(
                     "SELECT config_json FROM intelligence_runs WHERE id=?", (run_id,)).fetchone()[0])).encode()).hexdigest()})

    @staticmethod
    def _checkpoint(cancel_event, progress, percent, message):
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Intelligent analysis was cancelled before persistence.")
        if progress:
            progress(percent, message)


def _configuration(raw):
    allowed = set(RULES)
    active = raw.get("active_rules", sorted(allowed))
    if not isinstance(active, (list, tuple, set)) or not set(active) <= allowed:
        raise ValueError("Configuration includes unknown forensic rule identifiers.")
    keywords = raw.get("keywords", [])
    if not isinstance(keywords, (list, tuple)) or len(keywords) > MAX_KEYWORDS:
        raise ValueError("Keyword configuration exceeds limits.")
    keywords = sorted({str(item).strip() for item in keywords if str(item).strip()})
    if any(len(item) > MAX_KEYWORD_CHARS for item in keywords):
        raise ValueError("A configured keyword exceeds 128 characters.")
    threshold = raw.get("min_messages_per_hour", 25)
    if isinstance(threshold, bool) or not isinstance(threshold, int) or not 2 <= threshold <= 10_000:
        raise ValueError("Activity threshold must be an integer between 2 and 10000.")
    perceptual_distance = raw.get("perceptual_distance_threshold", 4)
    if (isinstance(perceptual_distance, bool) or not isinstance(perceptual_distance, int)
            or not 0 <= perceptual_distance <= 16):
        raise ValueError("Perceptual image distance threshold must be an integer from 0 to 16.")
    analyze_media = raw.get("analyze_multimedia", True)
    if not isinstance(analyze_media, bool):
        raise ValueError("analyze_multimedia must be boolean.")
    allow_external = raw.get("allow_external_tools", False)
    if not isinstance(allow_external, bool):
        raise ValueError("allow_external_tools must be boolean.")
    conversation_id = raw.get("conversation_id")
    if conversation_id is not None and (not isinstance(conversation_id, str) or len(conversation_id) > 128):
        raise ValueError("conversation_id must identify one conversation in the selected analysis.")
    start_date, end_date = raw.get("start_local_date"), raw.get("end_local_date")
    try:
        start = date_type.fromisoformat(start_date) if start_date else None
        end = date_type.fromisoformat(end_date) if end_date else None
    except (TypeError, ValueError) as error:
        raise ValueError("Period limits must use YYYY-MM-DD local dates.") from error
    if start and end and start > end:
        raise ValueError("Period start date must not be later than its end date.")
    return {"active_rules": sorted(active), "keywords": keywords,
            "min_messages_per_hour": threshold, "perceptual_distance_threshold": perceptual_distance,
            "analyze_multimedia": analyze_media,
            # Kept only to validate legacy callers. No executable tool is invoked.
            "allow_external_tools": False,
            "conversation_id": conversation_id,
            "start_local_date": start.isoformat() if start else None,
            "end_local_date": end.isoformat() if end else None,
            "scope": "ONE_SELECTED_COMPLETED_ANALYSIS"}


def _stable_id(scope, item):
    payload = {key: item.get(key) for key in ("rule_id", "artifact_type", "message_id", "start_offset",
        "end_offset", "value_original", "attachment_id")}
    digest = hashlib.sha256((scope + _canonical(payload)).encode("utf-8")).hexdigest()
    return digest[:32]


def _hashable_summary(summary, candidates, artifacts, media, configuration, source_sha256,
                      source_analysis_configuration, evidence_hashes, message_provenance,
                      *, current_evidence_id):
    network = summary["network"]
    nodes = {node["id"]: (node["kind"], node["label"]) for node in network["nodes"]}
    stable_network = {
        "model": network["model"],
        "nodes": sorted(((node["kind"], node["label"], node.get("conversation_label"),
            node.get("conversation_type"), bool(node.get("observed", False)), node["degree"])
            for node in network["nodes"]), key=repr),
        "edges": sorted(((nodes.get(edge["participant_id"]), nodes.get(edge["conversation_id"]),
            edge["message_count"], edge["sent_count"], edge["received_count"],
            edge["first_local"], edge["last_local"]) for edge in network["edges"]), key=repr),
        "participant_metrics": sorted(((item["label"], item["message_count"], item["conversation_count"])
            for item in network["participant_metrics"]), key=repr),
        "conversation_metrics": sorted(((item["label"], item["conversation_type"],
            item["observed_participant_count"]) for item in network["conversation_metrics"]), key=repr),
    }
    timeline = summary["timeline"]
    stable_timeline = {key: value for key, value in timeline.items() if key not in {"by_participant", "key_events"}}
    stable_timeline["by_participant"] = sorted(timeline["by_participant"].items())
    stable_timeline["key_events"] = sorted(((event["kind"], event.get("source_name"),
        event.get("line_start"), event.get("line_end"), event.get("timestamp_original"),
        event.get("timestamp_local"), event.get("timestamp_utc")) for event in timeline["key_events"]), key=repr)

    def source_keys(message_ids):
        return sorted(((message_provenance[message_id].get("source_name"),
            message_provenance[message_id].get("line_start"),
            message_provenance[message_id].get("line_end"))
            for message_id in set(message_ids) if message_id in message_provenance), key=repr)

    candidate_observations = []
    for item in candidates:
        candidate_evidence_hashes = sorted(evidence_hashes[evidence_id]
            for evidence_id in item.get("evidence_ids", [])
            if evidence_id in evidence_hashes and evidence_hashes[evidence_id])
        candidate_observations.append((item["rule_id"], item["rule_version"], item["title"],
            item["description"], item["methodology"], item["limitations"], item["relevance"],
            candidate_evidence_hashes, source_keys(item.get("message_ids", [])),
            _stable_detail(item.get("detail", {}), evidence_hashes)))

    stable_artifacts = [(item["rule_id"], item["rule_version"], item["artifact_type"],
        item["value_original"], item.get("value_normalized"), item["validation_status"],
        item.get("start_offset"), item.get("end_offset"), source_keys([item.get("message_id")]),
        _stable_detail(item.get("detail", {}), evidence_hashes)) for item in artifacts]
    stable_media = [(item["filename"], item["format_detected"], item["extension_declared"],
        item["status"], item.get("metadata", {}), item.get("tools", {}),
        item.get("reference_hashes", {}), sorted(item.get("warnings", [])),
        sorted((derived.get("artifact_type"), derived.get("sequence"), derived.get("timestamp_seconds"),
            derived.get("sha256"), derived.get("mime_type")) for derived in item.get("derived_artifacts", [])),
        source_keys([item.get("message_id")] + [reference.get("message_id")
            for reference in item.get("message_references", [])]),
        sorted((reference.get("source_name"), reference.get("line_start"), reference.get("line_end"),
            reference.get("referenced_name"), reference.get("normalized_name"),
            reference.get("source_start_offset"), reference.get("source_end_offset"),
            reference.get("matched_member_name"), reference.get("match_status"), reference.get("candidate_count"))
            for reference in item.get("message_references", []))) for item in media]

    return {"result_hash_version": RESULT_HASH_VERSION,
        "engine_version": summary["engine_version"], "configuration": configuration,
        "source_analysis_configuration": source_analysis_configuration,
        "active_rule_versions": {rule_id: RULES[rule_id] for rule_id in configuration["active_rules"]},
        "source_sha256": source_sha256, "artifact_count": summary["artifact_count"],
        "candidate_count": summary["candidate_count"], "multimedia_count": summary["multimedia_count"],
        "multimedia_inventory": summary.get("multimedia_inventory", {}),
        "verified_case_context_evidence_sha256s": sorted(value for evidence_id, value in evidence_hashes.items()
            if evidence_id != current_evidence_id and value),
        "skipped_unverified_prior_analysis_count": summary["skipped_unverified_prior_analysis_count"],
        "network": stable_network, "timeline": stable_timeline, "limitations": summary["limitations"],
        "candidate_observations": sorted(candidate_observations, key=repr),
        "artifacts": sorted(stable_artifacts, key=repr),
        "media": sorted(stable_media, key=repr)}


def _stable_detail(value, evidence_hashes):
    unstable = {"id", "message_id", "attachment_id", "source_reference_id", "analysis_id",
                "intelligence_run_id", "participant_id", "conversation_id", "reference_id", "prior_artifact_ids",
                "artifact_id", "artifact_ids"}
    if isinstance(value, dict):
        output = {}
        for key, item in sorted(value.items()):
            if key in unstable:
                continue
            if key == "evidence_id":
                output["evidence_sha256"] = evidence_hashes.get(item) or "UNRESOLVED_EVIDENCE"
            elif key == "evidence_ids":
                output["evidence_sha256s"] = sorted(evidence_hashes.get(value) or "UNRESOLVED_EVIDENCE"
                    for value in item)
            else:
                stable_value = _stable_detail(item, evidence_hashes)
                output[key] = sorted(stable_value, key=repr) if key == "entries" and isinstance(stable_value, list) else stable_value
        return output
    if isinstance(value, (list, tuple)):
        return [_stable_detail(item, evidence_hashes) for item in value]
    return value


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _result_sha256(semantic_payload):
    return hashlib.sha256(_canonical(semantic_payload).encode("utf-8")).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _actor(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A declared investigator is required.")
    return value.strip()[:256]


def _phone_key(value):
    if not value:
        return None
    digits = "".join(character for character in str(value) if character.isdecimal())
    return ("+" if str(value).lstrip().startswith("+") else "") + digits if 7 <= len(digits) <= 15 else None


def _phone_digits(value):
    return "".join(character for character in value if character.isdecimal())


def _filter_period(messages, start_date, end_date):
    if not start_date and not end_date:
        return messages
    start = date_type.fromisoformat(start_date) if start_date else None
    end = date_type.fromisoformat(end_date) if end_date else None
    selected = []
    for message in messages:
        try:
            day = datetime.fromisoformat(message["timestamp_local"]).date() if message.get("timestamp_local") else None
        except ValueError:
            day = None
        if day is not None and (start is None or day >= start) and (end is None or day <= end):
            selected.append(message)
    return selected
