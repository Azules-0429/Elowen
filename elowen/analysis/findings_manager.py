"""Persistent candidate/manual findings with review history and audit events."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import uuid

from elowen.core.audit_manager import AuditManager
from elowen.database.connection import get_connection
from elowen.database.intelligence_schema import initialize_intelligence_database


STATUSES = {"CANDIDATE", "UNDER_REVIEW", "CONFIRMED", "REJECTED"}


class FindingsManager:
    def __init__(self, db_path):
        self.db_path = db_path
        initialize_intelligence_database(db_path)
        self.audit = AuditManager(db_path)

    def list_findings(self, case_id, *, status=None, text=None):
        query = "SELECT * FROM findings WHERE case_id=?"
        parameters = [case_id]
        if status in STATUSES:
            query += " AND review_status=?"
            parameters.append(status)
        if text:
            query += " AND (title LIKE ? OR description LIKE ? OR observations LIKE ?)"
            pattern = f"%{text}%"
            parameters.extend([pattern, pattern, pattern])
        query += " ORDER BY created_at_utc DESC, id"
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute(query, parameters).fetchall()
            output = []
            for row in rows:
                item = dict(row)
                item["evidence_ids"] = [entry[0] for entry in connection.execute(
                    "SELECT evidence_id FROM finding_evidence WHERE finding_id=? ORDER BY evidence_id", (item["id"],))]
                output.append(item)
            return output

    def get_finding(self, finding_id):
        with closing(get_connection(self.db_path)) as connection:
            row = connection.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
            if not row:
                return None
            item = dict(row)
            item["evidence_ids"] = [entry[0] for entry in connection.execute(
                "SELECT evidence_id FROM finding_evidence WHERE finding_id=? ORDER BY evidence_id", (finding_id,))]
            item["sources"] = [dict(source) for source in connection.execute(
                "SELECT fs.source_reference_id,fs.message_id,fs.artifact_id,s.source_name,s.source_kind,m.line_start,m.line_end "
                "FROM finding_sources fs LEFT JOIN source_references s ON s.id=fs.source_reference_id "
                "LEFT JOIN messages m ON m.id=fs.message_id WHERE fs.finding_id=? ORDER BY fs.id", (finding_id,))]
            item["revisions"] = [dict(revision) for revision in connection.execute(
                "SELECT * FROM finding_revisions WHERE finding_id=? ORDER BY changed_at_utc,id", (finding_id,))]
            return item

    def update_review(self, finding_id, *, actor, status=None, observations=None, relevance=None,
                      title=None, description=None, methodology=None, limitations=None):
        actor = _actor(actor)
        if status is not None and status not in STATUSES:
            raise ValueError("Unsupported finding review status.")
        if relevance is not None and relevance not in {"INFORMATIONAL", "LOW", "MEDIUM", "HIGH"}:
            raise ValueError("Unsupported finding relevance.")
        now = datetime.now(timezone.utc).isoformat()
        changes = {key: value for key, value in {"status": status, "observations": observations,
                    "relevance": relevance, "title": title, "description": description,
                    "methodology": methodology, "limitations": limitations}.items() if value is not None}
        if not changes:
            raise ValueError("At least one review field must change.")
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
            if not row:
                raise ValueError("Finding does not exist.")
            previous = row["review_status"]
            updated = status or previous
            columns = {"review_status": updated, "updated_at_utc": now}
            for key in ("observations", "relevance", "title", "description", "methodology", "limitations"):
                if key in changes:
                    columns[key] = str(changes[key])[:20_000]
            assignments = ",".join(f"{key}=?" for key in columns)
            connection.execute(f"UPDATE findings SET {assignments} WHERE id=?", (*columns.values(), finding_id))
            connection.execute("INSERT INTO finding_revisions VALUES (?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, finding_id, actor, now, previous, updated,
                 json.dumps(changes, ensure_ascii=False, sort_keys=True)))
            self.audit.append_event(connection, "FINDING_REVIEWED", actor, "SUCCESS",
                                    row["case_id"], row["evidence_id"],
                                    {"finding_id": finding_id, "previous_status": previous,
                                     "new_status": updated, "fields": sorted(changes)})
        return self.get_finding(finding_id)

    def create_manual(self, *, case_id, evidence_id, analysis_id, intelligence_run_id, actor,
                      title, description, methodology, limitations, relevance="INFORMATIONAL"):
        actor = _actor(actor)
        title, description = title.strip(), description.strip()
        if not title or not description or not methodology.strip() or not limitations.strip():
            raise ValueError("Title, description, methodology and limitations are required.")
        return self._insert_candidate(case_id, evidence_id, analysis_id, intelligence_run_id, actor,
            {"rule_id": None, "rule_version": None, "finding_type": "MANUAL_OBSERVATION",
             "origin": "MANUAL", "title": title[:500], "description": description[:20_000],
             "methodology": methodology[:20_000], "limitations": limitations[:20_000],
             "relevance": relevance, "dedupe_key": uuid.uuid4().hex,
             "evidence_ids": [evidence_id], "message_ids": []})

    def export_json(self, path, *, case_id, actor):
        actor = _actor(actor)
        target = Path(path).expanduser().resolve()
        if target.suffix.casefold() != ".json" or not target.parent.is_dir():
            raise ValueError("Choose a JSON file in an existing directory.")
        records = [self.get_finding(row["id"]) for row in self.list_findings(case_id)]
        payload = json.dumps({"format": "elowen-findings-v1", "case_id": case_id,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(), "findings": records},
            ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
        temporary = None
        try:
            handle, temporary = tempfile.mkstemp(prefix=".elowen-findings-", suffix=".tmp", dir=target.parent)
            with os.fdopen(handle, "wb") as stream:
                stream.write(payload); stream.flush(); os.fsync(stream.fileno())
            os.replace(temporary, target)
            temporary = None
        finally:
            if temporary is not None:
                try: os.unlink(temporary)
                except FileNotFoundError: pass
        self.audit.record_event("FINDINGS_EXPORTED", actor, "SUCCESS", case_id=case_id,
            details={"finding_count": len(records), "sha256": hashlib.sha256(payload).hexdigest()})
        return {"path": str(target), "finding_count": len(records)}

    def _insert_candidate(self, case_id, evidence_id, analysis_id, intelligence_run_id, actor, candidate):
        now = datetime.now(timezone.utc).isoformat()
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            finding_id = self.persist_candidate(connection, case_id, evidence_id, analysis_id,
                                                intelligence_run_id, actor, candidate, now)
            if candidate.get("origin") == "MANUAL":
                self.audit.append_event(connection, "FINDING_CREATED", actor, "SUCCESS", case_id, evidence_id,
                    {"finding_id": finding_id, "analysis_id": analysis_id, "intelligence_run_id": intelligence_run_id})
            return finding_id

    @staticmethod
    def persist_candidate(connection, case_id, evidence_id, analysis_id, intelligence_run_id,
                          actor, candidate, now=None):
        now = now or datetime.now(timezone.utc).isoformat()
        finding_id = uuid.uuid4().hex
        connection.execute("""INSERT OR IGNORE INTO findings
                (id,case_id,evidence_id,analysis_id,intelligence_run_id,rule_id,rule_version,
                 finding_type,origin,title,description,methodology,created_at_utc,investigator,
                 relevance,review_status,observations,limitations,dedupe_key,updated_at_utc)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (finding_id, case_id, evidence_id, analysis_id, intelligence_run_id,
                 candidate.get("rule_id"), candidate.get("rule_version"), candidate["finding_type"],
                 candidate.get("origin", "AUTOMATIC"), candidate["title"], candidate["description"],
                 candidate["methodology"], now, actor, candidate.get("relevance", "INFORMATIONAL"),
                 "CANDIDATE", "", candidate["limitations"], candidate["dedupe_key"], now))
        existing = connection.execute("SELECT id FROM findings WHERE intelligence_run_id=? AND dedupe_key=?",
                                      (intelligence_run_id, candidate["dedupe_key"])).fetchone()
        finding_id = existing["id"]
        for evidence in sorted(set(candidate.get("evidence_ids") or [evidence_id])):
            connection.execute("INSERT OR IGNORE INTO finding_evidence VALUES (?,?)", (finding_id, evidence))
        for message_id in sorted(set(filter(None, candidate.get("message_ids", [])))):
            source = connection.execute("SELECT source_reference_id FROM messages WHERE id=?", (message_id,)).fetchone()
            connection.execute("INSERT OR IGNORE INTO finding_sources VALUES (?,?,?,?,?)",
                (uuid.uuid4().hex, finding_id, source[0] if source else None, message_id, None))
        for source_reference_id in sorted(set(filter(None, candidate.get("source_reference_ids", [])))):
            source = connection.execute("SELECT id FROM source_references WHERE id=? AND analysis_id=?",
                (source_reference_id, analysis_id)).fetchone()
            if not source:
                continue
            linked = connection.execute("""SELECT 1 FROM finding_sources WHERE finding_id=?
                AND source_reference_id=? AND message_id IS NULL AND artifact_id IS NULL""",
                (finding_id, source_reference_id)).fetchone()
            if not linked:
                connection.execute("INSERT INTO finding_sources VALUES (?,?,?,?,?)",
                    (uuid.uuid4().hex, finding_id, source_reference_id, None, None))
        artifact_ids = set(candidate.get("detail", {}).get("prior_artifact_ids", []))
        artifact_id = candidate.get("detail", {}).get("artifact_id")
        if artifact_id:
            artifact_ids.add(artifact_id)
        for artifact_id in sorted(artifact_ids):
            source = connection.execute("SELECT source_reference_id,message_id FROM intelligence_artifacts WHERE id=?", (artifact_id,)).fetchone()
            if source:
                connection.execute("INSERT INTO finding_sources VALUES (?,?,?,?,?)",
                    (uuid.uuid4().hex, finding_id, source["source_reference_id"], source["message_id"], artifact_id))
        connection.execute("INSERT OR IGNORE INTO finding_revisions VALUES (?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, finding_id, actor, now, None, "CANDIDATE",
             json.dumps({"origin": candidate.get("origin", "AUTOMATIC")}, sort_keys=True)))
        return finding_id


def _actor(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A declared investigator is required.")
    return value.strip()[:256]
