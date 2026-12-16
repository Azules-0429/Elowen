"""Orchestrates local, provenance-linked WhatsApp TXT/ZIP analyses."""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import unicodedata
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from elowen.config import DATABASE_PATH, WORKSPACE_DIR
from elowen.core.audit_manager import AuditManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.integrity import calculate_hashes
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.database.connection import get_connection
from elowen.database.analysis_schema import initialize_analysis_database
from elowen.domain.contracts import AnalysisValidationError, WhatsAppAnalysisRequest
from elowen.parsers.whatsapp_txt import PARSER_VERSION, ParseWarning, parse_whatsapp_txt
from elowen.parsers.whatsapp_zip import read_whatsapp_zip


MAX_TXT_BYTES = 100 * 1024 * 1024
MAX_ZIP_ARCHIVE_BYTES = 500 * 1024 * 1024


class AnalysisManager:
    """Each invocation creates a new immutable-by-policy analysis run."""

    def __init__(self, db_path=DATABASE_PATH, evidence_dir=WORKSPACE_DIR / "evidence",
                 work_copy_dir=WORKSPACE_DIR / "workcopies"):
        self.db_path = Path(db_path)
        self.evidence_manager = EvidenceManager(self.db_path, evidence_dir)
        self.work_copy_manager = WorkCopyManager(self.db_path, evidence_dir, work_copy_dir)
        self.audit = AuditManager(self.db_path)
        initialize_analysis_database(self.db_path)

    def analyze(self, evidence_id: str, work_copy_id: str, *, actor: str,
                date_format="AUTO", owner=None, conversation_type="AUTO", timezone_name=None) -> dict:
        """Backward-compatible API; new GUI callers should pass a typed request."""
        evidence = self.evidence_manager.get_evidence(evidence_id)
        if not evidence:
            raise AnalysisValidationError("Evidence was not found.")
        request = WhatsAppAnalysisRequest(
            case_id=evidence["case_id"], evidence_id=evidence_id,
            work_copy_id=work_copy_id, actor=actor, owner_identifier=None,
            date_format=date_format, conversation_type=conversation_type,
            timezone_name=timezone_name,
        )
        legacy_owner = self._normalize_legacy_owner(owner)
        return self._execute_request(request, owner_label=legacy_owner)

    def analyze_request(self, request: WhatsAppAnalysisRequest) -> dict:
        """Validate provenance and execute a request from the application layer."""
        if not isinstance(request, WhatsAppAnalysisRequest):
            raise TypeError("WhatsApp analysis requires a WhatsAppAnalysisRequest.")
        owner_label = self._resolve_owner_identifier(request)
        return self._execute_request(request, owner_label=owner_label)

    @staticmethod
    def _normalize_legacy_owner(owner):
        if owner is None:
            return None
        if not isinstance(owner, str):
            raise AnalysisValidationError("Owner must be an observed participant label or None.")
        return owner.strip() or None

    def _resolve_owner_identifier(self, request: WhatsAppAnalysisRequest):
        if request.owner_identifier is None:
            return None
        with closing(get_connection(self.db_path)) as connection:
            row = connection.execute("""SELECT p.name FROM participants p
                JOIN analysis_runs r ON r.id=p.analysis_id
                WHERE p.id=? AND r.case_id=? AND r.evidence_id=? AND r.status='COMPLETED'""",
                (request.owner_identifier, request.case_id, request.evidence_id)).fetchone()
        if row is None:
            raise AnalysisValidationError("Selected owner is not an observed participant in this evidence.")
        return row["name"]

    def _execute_request(self, request: WhatsAppAnalysisRequest, *, owner_label) -> dict:
        evidence_id = request.evidence_id
        work_copy_id = request.work_copy_id
        actor = request.actor
        date_format = request.date_format
        conversation_type = request.conversation_type
        timezone_name = request.timezone_name
        owner = owner_label
        zone = None
        if timezone_name:
            try:
                zone = ZoneInfo(timezone_name)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise AnalysisValidationError("Timezone must be a valid IANA timezone name.") from exc
        evidence = self.evidence_manager.get_evidence(evidence_id)
        copy_record = self.work_copy_manager.get_work_copy(work_copy_id)
        if (not evidence or evidence["case_id"] != request.case_id
                or not copy_record or copy_record["evidence_id"] != evidence_id
                or copy_record["case_id"] != evidence["case_id"]):
            raise AnalysisValidationError("Case, evidence and working copy do not match.")
        evidence_check = self.evidence_manager.verify_evidence(evidence_id, actor=actor)
        work_check = self.work_copy_manager.verify_work_copy(work_copy_id)
        reference_hashes = {k: copy_record[k] for k in ("md5", "sha1", "sha256")}
        if (not evidence_check["verified"] or not work_check["verified"]
                or copy_record["size_bytes"] != evidence["size_bytes"] or reference_hashes != {
            k: evidence[k] for k in ("md5", "sha1", "sha256")
        }):
            raise ValueError("Evidence integrity or working-copy verification failed.")
        path = self.work_copy_manager.get_work_copy_path(work_copy_id)
        before_stat = path.stat()
        before_hashes = calculate_hashes(path)
        run_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        config = {"date_format": date_format, "owner": owner,
                  "conversation_type": conversation_type, "timezone": timezone_name}
        suffix = path.suffix.casefold()
        with path.open("rb") as source_stream:
            signature = source_stream.read(16)
        if suffix in {".crypt12", ".crypt14", ".crypt15"}:
            parser = f"encrypted_{suffix[1:]}_unsupported"
        elif signature.startswith(b"SQLite format 3\x00"):
            parser = "sqlite_unvalidated"
        else:
            parser = "whatsapp_txt" if suffix == ".txt" else "whatsapp_zip" if suffix == ".zip" else "unsupported"

        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""INSERT INTO analysis_runs
                (id,case_id,evidence_id,work_copy_id,parser,parser_version,configuration_json,
                 started_at_utc,status,source_hashes_json)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (run_id,evidence["case_id"],evidence_id,work_copy_id,parser,
                 PARSER_VERSION, json.dumps(config, ensure_ascii=False, sort_keys=True), now,
                 "RUNNING", json.dumps(reference_hashes, sort_keys=True)))
            self.audit.append_event(connection, "ANALYSIS_STARTED", actor, "SUCCESS",
                                    evidence["case_id"], evidence_id,
                                    {"analysis_id": run_id, "work_copy_id": work_copy_id,
                                     "parser": parser, "parser_version": PARSER_VERSION,
                                     "source_sha256": reference_hashes["sha256"],
                                     "owner_participant_id": request.owner_identifier})
        try:
            if parser.startswith("encrypted_"):
                raise ValueError(f"Encrypted WhatsApp backup ({suffix[1:]}) detected; decryption is not implemented.")
            if parser == "sqlite_unvalidated":
                raise ValueError("SQLite database detected, but no documented and validated WhatsApp schema adapter is available yet.")
            if parser == "unsupported":
                raise ValueError("Unsupported evidence format. This build analyzes TXT and ZIP exports only; SQLite adapters are not validated yet.")
            if suffix == ".txt":
                if before_stat.st_size > MAX_TXT_BYTES:
                    raise ValueError("TXT file exceeds the configured analysis size limit.")
                data = path.read_bytes()
                parsed = parse_whatsapp_txt(data, date_format=date_format, owner=owner)
                package = {"conversations": [{"name": path.name, "data": data, "parsed": parsed,
                                               "sha256": hashlib.sha256(data).hexdigest()}],
                           "attachments": [], "warnings": []}
            else:
                if before_stat.st_size > MAX_ZIP_ARCHIVE_BYTES:
                    raise ValueError("ZIP archive exceeds the configured compressed input limit.")
                package = read_whatsapp_zip(path.read_bytes(), date_format=date_format, owner=owner)
            if zone is not None:
                self._normalize_with_timezone(package, zone)
            after_stat = path.stat()
            after_hashes = calculate_hashes(path)
            if (before_hashes != after_hashes or before_stat.st_size != after_stat.st_size
                    or before_stat.st_mtime_ns != after_stat.st_mtime_ns
                    or after_hashes != reference_hashes):
                raise ValueError("Working copy changed during analysis; results were invalidated.")
            summary = self._persist_results(run_id, evidence, actor, config, package, parser)
            return {"analysis_id": run_id, "status": "COMPLETED", **summary}
        except Exception as exc:
            with closing(get_connection(self.db_path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("UPDATE analysis_runs SET status='FAILED', finished_at_utc=?, error_code=? WHERE id=?",
                                   (datetime.now(timezone.utc).isoformat(), type(exc).__name__, run_id))
                self.audit.append_event(connection, "ANALYSIS_FAILED", actor, "FAILURE",
                                        evidence["case_id"], evidence_id,
                                        {"analysis_id": run_id, "error_type": type(exc).__name__})
            raise

    def verify_analysis_provenance(self, analysis_id: str, *, actor: str) -> dict:
        """Recheck preserved/copy hashes and source hashes referenced by a run."""
        actor = actor.strip() if isinstance(actor, str) else ""
        if not actor:
            raise ValueError("A declared investigator is required.")
        with closing(get_connection(self.db_path)) as connection:
            run = connection.execute("SELECT * FROM analysis_runs WHERE id=?", (analysis_id,)).fetchone()
            refs = connection.execute("SELECT * FROM source_references WHERE analysis_id=?", (analysis_id,)).fetchall()
            stored_attachments = connection.execute("SELECT * FROM attachments WHERE analysis_id=? AND sha256 IS NOT NULL", (analysis_id,)).fetchall()
        if not run or run["status"] != "COMPLETED":
            raise ValueError("Only a completed analysis can have its provenance verified.")
        evidence_check = self.evidence_manager.verify_evidence(run["evidence_id"], actor=actor)
        copy_check = self.work_copy_manager.verify_work_copy(run["work_copy_id"])
        expected = json.loads(run["source_hashes_json"])
        valid = evidence_check["verified"] and copy_check["verified"]
        valid = valid and evidence_check["calculated"] == expected and copy_check["calculated"] == expected
        source_checks = {}
        try:
            if valid and run["parser"] == "whatsapp_txt":
                source = next((ref for ref in refs if ref["source_kind"] == "TXT"), None)
                source_checks[source["source_name"] if source else "TXT"] = bool(source and source["source_sha256"] == expected["sha256"])
            elif valid and run["parser"] == "whatsapp_zip":
                path = self.work_copy_manager.get_work_copy_path(run["work_copy_id"])
                package = read_whatsapp_zip(path.read_bytes())
                ref_by_key = {(ref["source_kind"], ref["source_name"].casefold()): ref["source_sha256"] for ref in refs}
                source_checks["ZIP_CONTAINER"] = ref_by_key.get(("ZIP_CONTAINER", str(self.evidence_manager.get_evidence(run["evidence_id"])["filename"]).casefold())) == package["archive_sha256"]
                for source in package["conversations"]:
                    key = ("TXT", source["name"].casefold())
                    source_checks[source["name"]] = ref_by_key.get(key) == source["sha256"]
                saved = {(row["original_name"].casefold(), row["sha256"]) for row in stored_attachments}
                for attachment in package["attachments"]:
                    source_checks[f"attachment:{attachment['name']}"] = (attachment["name"].casefold(), attachment["sha256"]) in saved
            else:
                source_checks["parser"] = False
        except (OSError, ValueError, KeyError):
            source_checks["source_read"] = False
        valid = valid and bool(source_checks) and all(source_checks.values())
        self.audit.record_event(
            "ANALYSIS_PROVENANCE_VERIFIED", actor,
            "SUCCESS" if valid else "WARNING",
            case_id=run["case_id"], evidence_id=run["evidence_id"],
            details={"analysis_id": analysis_id, "work_copy_id": run["work_copy_id"],
                     "evidence_verified": bool(evidence_check["verified"]),
                     "work_copy_verified": bool(copy_check["verified"]),
                     "source_reference_count": len(refs), "source_checks": source_checks},
        )
        return {"verified": valid, "analysis_id": analysis_id, "source_checks": source_checks,
                "evidence_verified": bool(evidence_check["verified"]),
                "work_copy_verified": bool(copy_check["verified"])}

    @staticmethod
    def _normalize_with_timezone(package, zone):
        for conversation in package["conversations"]:
            parsed = conversation["parsed"]
            for message in parsed.messages:
                if not message.timestamp_local:
                    continue
                naive = datetime.fromisoformat(message.timestamp_local)
                candidates = []
                for fold in (0, 1):
                    aware = naive.replace(tzinfo=zone, fold=fold)
                    roundtrip = aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
                    if roundtrip == naive and all(aware.utcoffset() != existing.utcoffset() for existing in candidates):
                        candidates.append(aware)
                if len(candidates) == 1:
                    message.timestamp_utc = candidates[0].astimezone(timezone.utc).isoformat()
                    message.timestamp_quality = "NORMALIZED_WITH_CONFIGURED_ZONE"
                else:
                    code = "NONEXISTENT_LOCAL_TIME" if not candidates else "AMBIGUOUS_LOCAL_TIME"
                    parsed.warnings.append(ParseWarning(
                        code, "Configured timezone does not uniquely normalize this local timestamp; UTC remains unset.",
                        message.line_start, message.line_end))

    def _persist_results(self, run_id, evidence, actor, config, package, parser):
        messages_count = participants_count = warnings_count = 0
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if parser == "whatsapp_zip":
                archive_source_id = uuid.uuid4().hex
                connection.execute("INSERT INTO source_references VALUES (?,?,?,?,?)",
                    (archive_source_id, run_id, evidence["filename"], "ZIP_CONTAINER", package["archive_sha256"]))
                package["archive_source_id"] = archive_source_id
            for source in package["conversations"]:
                source_id = uuid.uuid4().hex
                conversation_id = uuid.uuid4().hex
                parsed = source["parsed"]
                observed = set(parsed.participants and [p["name"] for p in parsed.participants] or [])
                observed_count = len(observed)
                kind = config["conversation_type"]
                if kind == "AUTO":
                    kind = "GROUP" if observed_count > 2 else "UNKNOWN"
                basis = "INVESTIGATOR_CONFIGURATION" if config["conversation_type"] != "AUTO" else "LIMITED_OBSERVED_PARTICIPANTS"
                connection.execute("INSERT INTO source_references VALUES (?,?,?,?,?)",
                                   (source_id, run_id, source["name"], "TXT", source["sha256"]))
                connection.execute("INSERT INTO conversations VALUES (?,?,?,?,?,?,?)",
                                   (conversation_id, run_id, source_id, Path(source["name"]).stem,
                                    kind, basis, source["name"]))
                participant_ids = {}
                for item in parsed.participants:
                    pid = uuid.uuid4().hex
                    participant_ids[item["name"]] = pid
                    connection.execute("INSERT INTO participants VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (pid, run_id, conversation_id, item["name"], item["phone"], None, source_id,
                         item["message_count"], item["first_activity"], item["last_activity"]))
                    connection.execute("INSERT INTO contacts VALUES (?,?,?,?,?,?)",
                        (uuid.uuid4().hex, run_id, pid, source_id, "OBSERVED", "WHATSAPP_EXPORT_SENDER_LABEL"))
                    participants_count += 1
                group_id = None
                if kind == "GROUP":
                    group_id = uuid.uuid4().hex
                    group_label = ("Group (declared)" if config["conversation_type"] == "GROUP"
                                   else "Group (limited sender inference)")
                    connection.execute("INSERT INTO groups VALUES (?,?,?,?,'OBSERVED_ONLY')",
                                       (group_id, run_id, conversation_id, group_label))
                    for pid in participant_ids.values():
                        connection.execute("INSERT INTO group_members VALUES (?,?,?)", (group_id, pid, "OBSERVED_AS_MESSAGE_SENDER"))
                message_ids = []
                for message in parsed.messages:
                    mid = uuid.uuid4().hex
                    message_ids.append((mid, message))
                    connection.execute("""INSERT INTO messages
                        (id,analysis_id,conversation_id,participant_id,source_reference_id,line_start,line_end,
                         byte_offset_start,byte_offset_end,original_timestamp,timestamp_local,timestamp_utc,
                         timestamp_quality,direction,message_type,text_original,deleted_indicator,edited_indicator,call_indicator)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (mid, run_id, conversation_id, participant_ids.get(message.participant), source_id,
                         message.line_start, message.line_end, message.byte_offset_start, message.byte_offset_end,
                         message.original_timestamp, message.timestamp_local, message.timestamp_utc, message.timestamp_quality,
                         message.direction, message.message_type, message.text_original,
                         int(message.deleted_indicator), int(message.edited_indicator), int(message.call_indicator)))
                    messages_count += 1
                for warning in parsed.warnings:
                    connection.execute("INSERT INTO parser_warnings VALUES (?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex, run_id, source_id, warning.code, warning.message,
                         warning.line_start, warning.line_end))
                    warnings_count += 1
                self._persist_txt_attachments(connection, run_id, conversation_id, source_id, source,
                                              message_ids, include_missing=parser == "whatsapp_txt")
            for warning in package.get("warnings", []):
                connection.execute("INSERT INTO parser_warnings VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, run_id, None, warning["code"], warning["message"], None, None))
                warnings_count += 1
            if parser == "whatsapp_zip":
                self._persist_zip_attachments(connection, run_id, package)
            connection.execute("UPDATE analysis_runs SET status='COMPLETED', finished_at_utc=? WHERE id=?",
                               (datetime.now(timezone.utc).isoformat(), run_id))
            self.audit.append_event(connection, "ANALYSIS_COMPLETED", actor, "SUCCESS",
                                    evidence["case_id"], evidence["id"],
                                    {"analysis_id": run_id, "conversation_count": len(package["conversations"]),
                                     "message_count": messages_count, "participant_count": participants_count,
                                     "warning_count": warnings_count})
        return {"conversation_count": len(package["conversations"]), "message_count": messages_count,
                "participant_count": participants_count, "warning_count": warnings_count}

    @staticmethod
    def _persist_txt_attachments(connection, run_id, conversation_id, source_id, source, message_ids, include_missing=True):
        for message_id, message in message_ids:
            if message.message_type == "MEDIA_OMITTED":
                connection.execute("INSERT INTO attachments VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, run_id, conversation_id, message_id, source_id,
                     "[media omitted]", "UNKNOWN", None, None, None, None, "MEDIA_OMITTED"))
            for name in message.attachment_references if include_missing else []:
                connection.execute("INSERT INTO attachments VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex, run_id, conversation_id, message_id, source_id,
                     name, _media_type(name), None, None, None, None, "REFERENCED_MISSING"))

    @staticmethod
    def _persist_zip_attachments(connection, run_id, package):
        def normalized(value):
            visible = "".join(character for character in value
                if unicodedata.category(character) != "Cf")
            return visible.replace("\\", "/").casefold().strip("/")

        def search_text(value):
            characters, starts, ends = [], [], []
            for offset, character in enumerate(value):
                if unicodedata.category(character) == "Cf":
                    continue
                characters.append(character); starts.append(offset); ends.append(offset + 1)
            return "".join(characters), starts, ends

        def basename(value):
            return normalized(value).rsplit("/", 1)[-1]

        physical = []
        exact_paths = {}
        exact_basenames = {}
        for item in package["attachments"]:
            attachment_id = uuid.uuid4().hex
            record = {**item, "id": attachment_id,
                      "conversation_ids": set(), "message_ids": set()}
            physical.append(record)
            exact_paths.setdefault(normalized(item["name"]), []).append(record)
            exact_basenames.setdefault(basename(item["name"]), []).append(record)

        conversation_rows = {}
        for source in package["conversations"]:
            row = connection.execute("SELECT id,source_reference_id FROM conversations WHERE analysis_id=? AND source_name=?",
                                     (run_id, source["name"])).fetchone()
            conversation_rows[source["name"]] = row

        references = []
        for source in package["conversations"]:
            conversation = conversation_rows[source["name"]]
            for message in source["parsed"].messages:
                message_row = connection.execute("SELECT id FROM messages WHERE analysis_id=? AND conversation_id=? AND line_start=? ORDER BY rowid LIMIT 1",
                    (run_id, conversation["id"], message.line_start)).fetchone()
                if not message_row:
                    continue
                body = message.text_original
                occurrences = []
                spans = list(getattr(message, "attachment_reference_spans", []))
                for index, name in enumerate(message.attachment_references):
                    if index < len(spans):
                        start, end = spans[index]
                    else:
                        start = body.find(name)
                        end = start + len(name) if start >= 0 else -1
                    if start >= 0 and end >= start:
                        occurrences.append({"name": body[start:end], "start": start, "end": end,
                                            "normalized": normalized(body[start:end]), "literal": False})

                # Strip Unicode format controls only in the search copy. Keep
                # exact source text and a map back to its original offsets.
                clean_body, original_starts, original_ends = search_text(body)
                literal_occurrences = []
                for member_basename in exact_basenames:
                    pattern = re.compile(r"(?<![\w.-])" + re.escape(member_basename) + r"(?![\w.-])",
                                         flags=re.IGNORECASE)
                    for match in pattern.finditer(clean_body):
                        start = original_starts[match.start()]
                        end = original_ends[match.end() - 1]
                        while start > 0 and unicodedata.category(body[start - 1]) == "Cf":
                            start -= 1
                        while end < len(body) and unicodedata.category(body[end]) == "Cf":
                            end += 1
                        literal_occurrences.append({"name": body[start:end], "start": start, "end": end,
                            "normalized": normalized(body[start:end]), "literal": True})
                for literal in literal_occurrences:
                    def same_source_occurrence(item):
                        overlaps=(item["start"] < literal["end"] and item["end"] > literal["start"])
                        if not overlaps:
                            return False
                        same_normalized_name=item["normalized"] == literal["normalized"]
                        contained_token=(item["start"] >= literal["start"] and item["end"] <= literal["end"]
                            and literal["normalized"].endswith(" " + item["normalized"]))
                        return same_normalized_name or contained_token
                    occurrences = [item for item in occurrences if not same_source_occurrence(item)]
                    if not any(item["start"] == literal["start"] and item["end"] == literal["end"]
                               for item in occurrences):
                        occurrences.append(literal)
                occurrences.sort(key=lambda item: (item["start"], item["end"], item["normalized"]))
                for occurrence in occurrences:
                    referenced_name = occurrence["name"]
                    path_candidates = exact_paths.get(normalized(referenced_name), [])
                    # WhatsApp TXT commonly names only the member basename. This is
                    # accepted only when that exact basename identifies one physical
                    # ZIP member; no fuzzy matching or approximate attribution occurs.
                    candidates = path_candidates or exact_basenames.get(basename(referenced_name), [])
                    match_status = "REFERENCED_MISSING" if not candidates else (
                        "EXACT_NAME_MATCH" if len(candidates) == 1 else "AMBIGUOUS_MATCH")
                    reference_id = uuid.uuid4().hex
                    for candidate in candidates:
                        candidate["conversation_ids"].add(conversation["id"])
                        candidate["message_ids"].add(message_row["id"])
                        references.append((reference_id, candidate["id"], candidate["name"], conversation,
                                           message_row, referenced_name, occurrence["normalized"],
                                           occurrence["start"], occurrence["end"], match_status, len(candidates)))
                    if not candidates:
                        references.append((reference_id, None, None, conversation, message_row, referenced_name,
                            occurrence["normalized"], occurrence["start"], occurrence["end"], match_status, 0))

        for item in physical:
            # Availability describes the physical bytes only. Exact/ambiguous
            # name association is recorded per occurrence in the relation table.
            status = "AVAILABLE"
            conversation_id = next(iter(item["conversation_ids"])) if len(item["conversation_ids"]) == 1 else None
            message_id = next(iter(item["message_ids"])) if len(item["message_ids"]) == 1 else None
            source_reference_id = None
            if conversation_id:
                source_row = connection.execute("SELECT source_reference_id FROM conversations WHERE id=?",
                                                (conversation_id,)).fetchone()
                source_reference_id = source_row["source_reference_id"]
            connection.execute("INSERT INTO attachments VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (item["id"], run_id, conversation_id, message_id,
                 source_reference_id or package["archive_source_id"], item["name"], item["media_type"],
                 item["size_bytes"], item["md5"], item["sha1"], item["sha256"], status))

        for (reference_id, attachment_id, matched_member_name, conversation, message_row,
             referenced_name, normalized_name, source_start, source_end, status, candidate_count) in references:
            connection.execute("""INSERT INTO attachment_message_references
                (id,reference_id,analysis_id,attachment_id,conversation_id,message_id,source_reference_id,
                 referenced_name,match_status,candidate_count,source_start_offset,source_end_offset,
                 normalized_name,matched_member_name) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, reference_id, run_id, attachment_id, conversation["id"],
                 message_row["id"], conversation["source_reference_id"], referenced_name, status,
                 candidate_count, source_start, source_end, normalized_name, matched_member_name))


def _media_type(name):
    ext = Path(name).suffix.casefold()
    if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp"}: return "IMAGE"
    if ext in {".mp4", ".mov", ".3gp"}: return "VIDEO"
    if ext in {".opus", ".ogg", ".mp3", ".m4a", ".wav"}: return "AUDIO"
    if ext in {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv"}: return "DOCUMENT"
    return "UNKNOWN"
