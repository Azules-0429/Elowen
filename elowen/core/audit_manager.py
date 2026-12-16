
import csv
import hashlib
import json
import uuid

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from elowen.config import DATABASE_PATH
from elowen.database.connection import get_connection

from elowen.database.audit_schema import (
    initialize_audit_database,
)


GENESIS_HASH = "0" * 64


EVENT_TYPES = {
    "CASE_CREATED",
    "CASE_UPDATED",
    "CASE_CLOSED",
    "EVIDENCE_IMPORTED",
    "EVIDENCE_IMPORT_FAILED",
    "INTEGRITY_VERIFIED",
    "INTEGRITY_MODIFIED",
    "INTEGRITY_MISSING",
    "INTEGRITY_ERROR",
    "WORK_COPY_CREATED",
    "WORK_COPY_FAILED",
    "ANALYSIS_STARTED",
    "ANALYSIS_COMPLETED",
    "ANALYSIS_FAILED",
    "ANALYSIS_PROVENANCE_VERIFIED",
    "INTELLIGENCE_STARTED",
    "INTELLIGENCE_COMPLETED",
    "INTELLIGENCE_FAILED",
    "MEDIA_AUDIO_DECODED_FOR_PLAYBACK",
    "MEDIA_VIDEO_DECODED_FOR_PLAYBACK",
    "MEDIA_IMAGE_PREVIEWED",
    "MEDIA_VIDEO_FRAME_EXPORTED",
    "DOCUMENT_ANALYSIS_REQUESTED",
    "DOCUMENT_FORMAT_DETECTED",
    "DOCUMENT_ANALYSIS_PERSISTED",
    "DOCUMENT_REJECTED",
    "DOCUMENT_ANALYSIS_FAILED",
    "DOCUMENT_OPERATION_CANCELLED",
    "GEOSPATIAL_ANALYSIS_REQUESTED",
    "GEOSPATIAL_ANALYSIS_COMPLETED",
    "GEOSPATIAL_ANALYSIS_FAILED",
    "GEOSPATIAL_ANALYSIS_CANCELLED",
    "FINDING_REVIEWED",
    "VCARD_IMPORTED",
    "FINDINGS_EXPORTED",
    "FINDING_CREATED",
    "REPORT_GENERATED",
    "AUDIT_EXPORTED",
    "AUDIT_BASELINE",
}


OUTCOMES = {
    "SUCCESS",
    "WARNING",
    "FAILURE",
}


HASH_FIELDS = (
    "id",
    "event_id",
    "case_id",
    "evidence_id",
    "event_type",
    "actor",
    "timestamp_utc",
    "outcome",
    "details_json",
    "previous_hash",
)


def utc_now():

    return datetime.now(
        timezone.utc
    ).isoformat()


def canonical_json(data):

    return json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def calculate_event_hash(event):

    payload = {
        key: event[key]
        for key in HASH_FIELDS
    }

    encoded = canonical_json(
        payload
    ).encode("utf-8")

    return hashlib.sha256(
        encoded
    ).hexdigest()


class AuditManager:

    def __init__(
        self,
        db_path: Path = DATABASE_PATH
    ):

        self.db_path = Path(db_path)

        initialize_audit_database(
            self.db_path
        )

    def record_event(
        self,
        event_type,
        actor,
        outcome="SUCCESS",
        case_id=None,
        evidence_id=None,
        details=None,
    ):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            with connection:

                connection.execute(
                    "BEGIN IMMEDIATE"
                )

                return self.append_event(
                    connection=connection,
                    event_type=event_type,
                    actor=actor,
                    outcome=outcome,
                    case_id=case_id,
                    evidence_id=evidence_id,
                    details=details,
                )

    def append_event(
        self,
        connection,
        event_type,
        actor,
        outcome="SUCCESS",
        case_id=None,
        evidence_id=None,
        details=None,
    ):

        if not connection.in_transaction:

            raise RuntimeError(
                "An active write transaction is required."
            )

        if event_type not in EVENT_TYPES:

            raise ValueError(
                f"Unsupported event: {event_type}"
            )

        if outcome not in OUTCOMES:

            raise ValueError(
                f"Invalid outcome: {outcome}"
            )

        if not isinstance(actor, str) or not actor.strip():

            raise ValueError(
                "The event actor is required."
            )

        if details is None:
            details = {}

        if not isinstance(details, dict):

            raise ValueError(
                "Event details must be a dictionary."
            )

        if case_id is not None:

            case = connection.execute(
                """
                SELECT id
                FROM cases
                WHERE id = ?
                """,
                (case_id,)
            ).fetchone()

            if case is None:

                raise ValueError(
                    "The associated case does not exist."
                )

        if evidence_id is not None:

            evidence = connection.execute(
                """
                SELECT case_id
                FROM evidences
                WHERE id = ?
                """,
                (evidence_id,)
            ).fetchone()

            if evidence is None:

                raise ValueError(
                    "The associated evidence does not exist."
                )

            if case_id is None:

                case_id = evidence["case_id"]

            elif case_id != evidence["case_id"]:

                raise ValueError(
                    "Evidence does not belong to the case."
                )

        previous = connection.execute(
            """
            SELECT id, event_hash
            FROM audit_events
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()

        previous_hash = (
            previous["event_hash"]
            if previous
            else GENESIS_HASH
        )

        sequence = connection.execute(
            """
            SELECT seq
            FROM sqlite_sequence
            WHERE name = ?
            """,
            ("audit_events",)
        ).fetchone()

        last_sequence = (
            sequence["seq"]
            if sequence
            else 0
        )

        last_id = (
            previous["id"]
            if previous
            else 0
        )

        next_id = max(
            last_id,
            last_sequence
        ) + 1

        event = {
            "id": next_id,
            "event_id": uuid.uuid4().hex,
            "case_id": case_id,
            "evidence_id": evidence_id,
            "event_type": event_type,
            "actor": actor.strip(),
            "timestamp_utc": utc_now(),
            "outcome": outcome,
            "details_json": canonical_json(details),
            "previous_hash": previous_hash,
        }

        event["event_hash"] = (
            calculate_event_hash(event)
        )

        connection.execute(
            """
            INSERT INTO audit_events (
                id,
                event_id,
                case_id,
                evidence_id,
                event_type,
                actor,
                timestamp_utc,
                outcome,
                details_json,
                previous_hash,
                event_hash
            )
            VALUES (
                :id,
                :event_id,
                :case_id,
                :evidence_id,
                :event_type,
                :actor,
                :timestamp_utc,
                :outcome,
                :details_json,
                :previous_hash,
                :event_hash
            )
            """,
            event
        )

        return event

    def get_event(self, event_id):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            row = connection.execute(
                """
                SELECT *
                FROM audit_events
                WHERE event_id = ?
                """,
                (event_id,)
            ).fetchone()

            return dict(row) if row else None

    def list_events(
        self,
        case_id=None,
        evidence_id=None,
        event_type=None,
        outcome=None,
    ):

        conditions = []
        parameters = []

        filters = {
            "case_id": case_id,
            "evidence_id": evidence_id,
            "event_type": event_type,
            "outcome": outcome,
        }

        for column, value in filters.items():

            if value is not None:

                conditions.append(
                    f"{column} = ?"
                )

                parameters.append(value)

        query = "SELECT * FROM audit_events"

        if conditions:

            query += (
                " WHERE "
                + " AND ".join(conditions)
            )

        query += " ORDER BY id DESC"

        with closing(
            get_connection(self.db_path)
        ) as connection:

            rows = connection.execute(
                query,
                parameters
            ).fetchall()

            return [
                dict(row)
                for row in rows
            ]

    def export_events(self, output_path, format, actor):
        """Export the complete audit history and record the export action."""
        if format not in {"json", "csv"}:
            raise ValueError("Unsupported audit export format.")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("The export operator is required.")

        events = self.list_events()
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if format == "json":
            payload = {
                "exported_at_utc": utc_now(),
                "events": events,
            }
            output_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        else:
            fields = [
                "id", "event_id", "case_id", "evidence_id", "event_type",
                "actor", "timestamp_utc", "outcome", "details_json",
                "previous_hash", "event_hash",
            ]
            with output_path.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(events)
        self.record_event(
            event_type="AUDIT_EXPORTED",
            actor=actor.strip(),
            outcome="SUCCESS",
            details={
                "format": format,
                "exported_event_count": len(events),
                "actor_basis": "DECLARED_NAME",
            },
        )
        return output_path

    def export_checkpoint(self, output_path, actor):
        """Write a verifiable chain head; this is not a signed or immutable anchor."""
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("The export operator is required.")

        verification = self.verify_chain()
        checkpoint = {
            "created_at_utc": utc_now(),
            "event_count": verification["events_checked"],
            "head_hash": verification["head_hash"],
            "chain_valid_at_export": verification["valid"],
            "note": "Hash-chain checkpoint; not a digital signature or immutable storage.",
        }
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(checkpoint, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.record_event(
            event_type="AUDIT_EXPORTED",
            actor=actor.strip(),
            outcome="SUCCESS",
            details={
                "format": "checkpoint",
                "exported_event_count": checkpoint["event_count"],
                "actor_basis": "DECLARED_NAME",
            },
        )
        return checkpoint

    def verify_chain(self):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            connection.execute("BEGIN")

            rows = connection.execute(
                """
                SELECT *
                FROM audit_events
                ORDER BY id ASC
                """
            ).fetchall()

            sequence = connection.execute(
                """
                SELECT seq
                FROM sqlite_sequence
                WHERE name = ?
                """,
                ("audit_events",)
            ).fetchone()

        expected_previous = GENESIS_HASH
        expected_id = 1

        for row in rows:

            event = dict(row)

            if event["id"] != expected_id:

                return {
                    "valid": False,
                    "events_checked": expected_id - 1,
                    "invalid_event": event["event_id"],
                    "reason": "SEQUENCE_MISMATCH",
                    "head_hash": expected_previous,
                }

            if event["previous_hash"] != expected_previous:

                return {
                    "valid": False,
                    "events_checked": expected_id - 1,
                    "invalid_event": event["event_id"],
                    "reason": "CHAIN_MISMATCH",
                    "head_hash": expected_previous,
                }

            calculated = calculate_event_hash(
                event
            )

            if calculated != event["event_hash"]:

                return {
                    "valid": False,
                    "events_checked": expected_id - 1,
                    "invalid_event": event["event_id"],
                    "reason": "HASH_MISMATCH",
                    "head_hash": expected_previous,
                }

            expected_previous = event["event_hash"]
            expected_id += 1

        recorded_sequence = (
            sequence["seq"]
            if sequence
            else 0
        )

        if recorded_sequence != len(rows):

            return {
                "valid": False,
                "events_checked": len(rows),
                "invalid_event": None,
                "reason": "SEQUENCE_MISMATCH",
                "head_hash": expected_previous,
            }

        return {
            "valid": True,
            "events_checked": len(rows),
            "invalid_event": None,
            "reason": None,
            "head_hash": expected_previous,
        }
