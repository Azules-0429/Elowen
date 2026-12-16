
import getpass
import shutil
import uuid

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from elowen.config import (
    DATABASE_PATH,
    WORKSPACE_DIR,
)

from elowen.core.integrity import (
    calculate_hashes,
    verify_integrity,
)

from elowen.core.audit_manager import (
    AuditManager,
)

from elowen.database.connection import (
    get_connection,
)


SUPPORTED_TYPES = {
    ".txt": "Chat exportado",
    ".zip": "Archivo comprimido",
    ".db": "Base de datos",
    ".sqlite": "Base de datos SQLite",
    ".sqlite3": "Base de datos SQLite",
    ".crypt12": "Respaldo cifrado",
    ".crypt14": "Respaldo cifrado",
    ".crypt15": "Respaldo cifrado",
    ".jpg": "Imagen",
    ".jpeg": "Imagen",
    ".png": "Imagen",
    ".webp": "Imagen",
    ".mp4": "Video",
    ".mov": "Video",
    ".opus": "Audio",
    ".ogg": "Audio",
    ".mp3": "Audio",
    ".m4a": "Audio",
    ".pdf": "Documento",
    ".vcf": "Agenda de contactos vCard",
}


INTEGRITY_EVENTS = {
    "VERIFIED": (
        "INTEGRITY_VERIFIED",
        "SUCCESS",
    ),
    "MODIFIED": (
        "INTEGRITY_MODIFIED",
        "WARNING",
    ),
    "MISSING": (
        "INTEGRITY_MISSING",
        "WARNING",
    ),
    "ERROR": (
        "INTEGRITY_ERROR",
        "FAILURE",
    ),
}


def utc_now():

    return datetime.now(
        timezone.utc
    ).isoformat()


class EvidenceManager:

    def __init__(
        self,
        db_path: Path = DATABASE_PATH,
        storage_dir: Path = WORKSPACE_DIR / "evidence"
    ):

        self.db_path = Path(db_path)

        self.storage_dir = Path(
            storage_dir
        ).resolve()

        self.storage_dir.mkdir(
            parents=True,
            exist_ok=True
        )

        self.audit = AuditManager(
            self.db_path
        )

    def import_evidence(
        self,
        case_id: int,
        source_path: Path,
        imported_by: str
    ) -> dict:

        try:
            source = Path(source_path).resolve()
        except (TypeError, ValueError, OSError) as error:
            raise ValueError("Se requiere una ruta de evidencia válida.") from error

        if not isinstance(imported_by, str) or not imported_by.strip():

            raise ValueError(
                "Debes identificar al responsable."
            )

        actor = imported_by.strip()

        with closing(
            get_connection(self.db_path)
        ) as connection:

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
                "El caso seleccionado no existe."
            )

        evidence_dir = None

        try:

            if not source.is_file():

                raise FileNotFoundError(
                    "El archivo seleccionado no existe."
                )

            if source.is_relative_to(
                self.storage_dir
            ):

                raise ValueError(
                    "Selecciona una evidencia externa."
                )

            extension = source.suffix.lower()

            if extension not in SUPPORTED_TYPES:

                raise ValueError(
                    f"Formato no compatible: {extension}"
                )

            source_stat = source.stat()

            source_hashes = calculate_hashes(
                source
            )

            evidence_id = uuid.uuid4().hex

            destination_dir = (
                self.storage_dir
                / str(case_id)
                / evidence_id
            )

            destination_dir.mkdir(
                parents=True,
                exist_ok=False
            )

            evidence_dir = destination_dir

            destination = (
                evidence_dir / source.name
            )

            shutil.copy2(
                source,
                destination
            )

            copied_hashes = calculate_hashes(
                destination
            )

            final_source_hashes = calculate_hashes(
                source
            )

            final_stat = source.stat()

            if (
                source_hashes != copied_hashes
                or source_hashes != final_source_hashes
                or source_stat.st_size != final_stat.st_size
                or source_stat.st_mtime_ns
                != final_stat.st_mtime_ns
            ):

                raise ValueError(
                    "La evidencia cambió durante "
                    "la incorporación."
                )

            timestamp = utc_now()

            source_modified = datetime.fromtimestamp(
                source_stat.st_mtime,
                tz=timezone.utc
            ).isoformat()

            record = {
                "id": evidence_id,
                "case_id": case_id,
                "filename": source.name,
                "original_path": str(source),
                "stored_path": str(
                    destination.relative_to(
                        self.storage_dir
                    )
                ),
                "evidence_type": SUPPORTED_TYPES[
                    extension
                ],
                "size_bytes": source_stat.st_size,
                "source_modified_at": source_modified,
                "imported_at": timestamp,
                "imported_by": actor,
                "md5": source_hashes["md5"],
                "sha1": source_hashes["sha1"],
                "sha256": source_hashes["sha256"],
                "integrity_status": "VERIFIED",
                "last_verified_at": timestamp,
            }

            query = """
            INSERT INTO evidences (
                id,
                case_id,
                filename,
                original_path,
                stored_path,
                evidence_type,
                size_bytes,
                source_modified_at,
                imported_at,
                imported_by,
                md5,
                sha1,
                sha256,
                integrity_status,
                last_verified_at
            )
            VALUES (
                :id,
                :case_id,
                :filename,
                :original_path,
                :stored_path,
                :evidence_type,
                :size_bytes,
                :source_modified_at,
                :imported_at,
                :imported_by,
                :md5,
                :sha1,
                :sha256,
                :integrity_status,
                :last_verified_at
            )
            """

            with closing(
                get_connection(self.db_path)
            ) as connection:

                with connection:

                    connection.execute(
                        "BEGIN IMMEDIATE"
                    )

                    connection.execute(
                        query,
                        record
                    )

                    self.audit.append_event(
                        connection=connection,
                        event_type="EVIDENCE_IMPORTED",
                        actor=actor,
                        outcome="SUCCESS",
                        case_id=case_id,
                        evidence_id=evidence_id,
                        details={
                            "filename": source.name,
                            "size_bytes": source_stat.st_size,
                            "source_hashes": source_hashes,
                            "preserved_hashes": copied_hashes,
                            "stored_path": record["stored_path"],
                            "integrity_status": "VERIFIED",
                            "actor_basis": "DECLARED_NAME",
                        },
                    )

        except Exception as error:

            if evidence_dir is not None:

                shutil.rmtree(
                    evidence_dir,
                    ignore_errors=True
                )

            try:

                self.audit.record_event(
                    event_type="EVIDENCE_IMPORT_FAILED",
                    actor=actor,
                    outcome="FAILURE",
                    case_id=case_id,
                    details={
                        "filename": source.name,
                        "error_type": type(error).__name__,
                        "error": str(error),
                        "actor_basis": "DECLARED_NAME",
                    },
                )

            except Exception as audit_error:

                error.add_note(
                    "Audit logging also failed: "
                    + str(audit_error)
                )

            raise

        return record

    def get_evidence(self, evidence_id: str):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            row = connection.execute(
                """
                SELECT *
                FROM evidences
                WHERE id = ?
                """,
                (evidence_id,)
            ).fetchone()

            return dict(row) if row else None

    def list_evidences(self, case_id: int):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM evidences
                WHERE case_id = ?
                ORDER BY imported_at DESC
                """,
                (case_id,)
            ).fetchall()

            return [
                dict(row)
                for row in rows
            ]

    def get_stored_file(self, evidence_id: str):

        evidence = self.get_evidence(
            evidence_id
        )

        if evidence is None:

            raise ValueError(
                "La evidencia no existe."
            )

        path = (
            self.storage_dir
            / evidence["stored_path"]
        ).resolve()

        if not path.is_relative_to(
            self.storage_dir
        ):

            raise ValueError(
                "Ruta de evidencia no válida."
            )

        return path

    def verify_evidence(
        self,
        evidence_id: str,
        actor: str | None = None
    ):

        evidence = self.get_evidence(
            evidence_id
        )

        if evidence is None:

            raise ValueError(
                "La evidencia no existe."
            )

        if actor is None:

            actor = getpass.getuser()

            actor_basis = "OS_ACCOUNT"

        else:
            if not isinstance(actor, str):
                raise ValueError("The declared investigator must be text or None.")
            actor = actor.strip()

            actor_basis = "DECLARED_NAME"

        if not actor:

            raise ValueError(
                "Debes identificar al responsable."
            )

        expected = {
            "md5": evidence["md5"],
            "sha1": evidence["sha1"],
            "sha256": evidence["sha256"],
        }

        result = {
            "verified": False,
            "calculated": {},
            "comparison": {},
        }

        observed_size = None
        error_details = None

        try:

            path = self.get_stored_file(
                evidence_id
            )

            before = path.stat()

            result = verify_integrity(
                path,
                expected
            )

            after = path.stat()

            observed_size = after.st_size

            if (
                before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
            ):

                raise OSError(
                    "Evidence changed during verification."
                )

            status = (
                "VERIFIED"
                if result["verified"]
                else "MODIFIED"
            )

        except FileNotFoundError as error:

            status = "MISSING"

            error_details = str(error)

        except (OSError, ValueError) as error:

            status = "ERROR"

            error_details = str(error)

        if status in ("MISSING", "ERROR"):

            result = {
                "verified": False,
                "calculated": {},
                "comparison": {},
            }

        event_type, outcome = INTEGRITY_EVENTS[
            status
        ]

        timestamp = utc_now()

        with closing(
            get_connection(self.db_path)
        ) as connection:

            with connection:

                connection.execute(
                    "BEGIN IMMEDIATE"
                )

                current = connection.execute(
                    """
                    SELECT integrity_status
                    FROM evidences
                    WHERE id = ?
                    """,
                    (evidence_id,)
                ).fetchone()

                if current is None:

                    raise ValueError(
                        "La evidencia no existe."
                    )

                previous_status = current[
                    "integrity_status"
                ]

                connection.execute(
                    """
                    UPDATE evidences
                    SET integrity_status = ?,
                        last_verified_at = ?
                    WHERE id = ?
                    """,
                    (
                        status,
                        timestamp,
                        evidence_id,
                    )
                )

                self.audit.append_event(
                    connection=connection,
                    event_type=event_type,
                    actor=actor,
                    outcome=outcome,
                    case_id=evidence["case_id"],
                    evidence_id=evidence_id,
                    details={
                        "filename": evidence["filename"],
                        "previous_status": previous_status,
                        "current_status": status,
                        "expected_hashes": expected,
                        "calculated_hashes": result["calculated"],
                        "comparison": result["comparison"],
                        "original_size_bytes": evidence["size_bytes"],
                        "observed_size_bytes": observed_size,
                        "verification_timestamp": timestamp,
                        "actor_basis": actor_basis,
                        "error": error_details,
                    },
                )

        result["status"] = status
        result["expected"] = expected
        result["observed_size_bytes"] = observed_size
        result["timestamp_utc"] = timestamp

        return result
