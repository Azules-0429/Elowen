
import shutil
import uuid
import getpass

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from elowen.config import (
    DATABASE_PATH,
    WORKSPACE_DIR,
)

from elowen.core.audit_manager import AuditManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.integrity import calculate_hashes

from elowen.database.connection import (
    get_connection,
)

from elowen.database.work_copy_schema import (
    initialize_work_copy_database,
)


class WorkCopyManager:

    def __init__(
        self,
        db_path: Path = DATABASE_PATH,
        evidence_dir: Path = WORKSPACE_DIR / "evidence",
        storage_dir: Path = WORKSPACE_DIR / "workcopies",
    ):

        self.db_path = Path(db_path)

        self.storage_dir = Path(
            storage_dir
        ).resolve()

        evidence_root = Path(
            evidence_dir
        ).resolve()

        if (
            self.storage_dir.is_relative_to(evidence_root)
            or evidence_root.is_relative_to(self.storage_dir)
        ):

            raise ValueError(
                "Evidence and working-copy storage "
                "must be separate."
            )

        self.storage_dir.mkdir(
            parents=True,
            exist_ok=True
        )

        initialize_work_copy_database(
            self.db_path
        )

        self.audit = AuditManager(
            self.db_path
        )

        self.evidence_manager = EvidenceManager(
            db_path=self.db_path,
            storage_dir=evidence_root,
        )

    def create_work_copy(
        self,
        evidence_id: str,
        actor: str | None,
        purpose: str = "FORENSIC_ANALYSIS",
        actor_basis: str = "DECLARED_NAME",
    ) -> dict:

        if not isinstance(evidence_id, str) or not evidence_id.strip():
            raise ValueError("A valid evidence ID is required.")
        evidence_id = evidence_id.strip()
        if not isinstance(actor_basis, str) or actor_basis not in {"DECLARED_NAME", "OS_ACCOUNT"}:
            raise ValueError("Unsupported operator identification basis.")

        if actor_basis == "OS_ACCOUNT":
            actor = getpass.getuser()
        else:
            actor = actor.strip() if isinstance(actor, str) else ""
        if not isinstance(purpose, str):
            raise ValueError("The working-copy purpose is required.")
        purpose = purpose.strip()

        if not actor:

            raise ValueError(
                "The investigator is required."
            )

        if not purpose:

            raise ValueError(
                "The working-copy purpose is required."
            )

        evidence = (
            self.evidence_manager.get_evidence(
                evidence_id
            )
        )

        if evidence is None:

            raise ValueError(
                "Evidence does not exist."
            )

        destination_dir = None

        try:

            verification = (
                self.evidence_manager.verify_evidence(
                    evidence_id,
                    actor=actor if actor_basis == "DECLARED_NAME" else None,
                )
            )

            if not verification["verified"]:

                raise ValueError(
                    "Working copy rejected: "
                    + verification["status"]
                )

            source = (
                self.evidence_manager.get_stored_file(
                    evidence_id
                )
            )

            expected = {
                "md5": evidence["md5"],
                "sha1": evidence["sha1"],
                "sha256": evidence["sha256"],
            }

            before = source.stat()

            if before.st_size != evidence["size_bytes"]:

                raise ValueError(
                    "Preserved evidence size mismatch."
                )

            copy_id = uuid.uuid4().hex

            new_directory = (
                self.storage_dir
                / str(evidence["case_id"])
                / evidence_id
                / copy_id
            )

            new_directory.mkdir(
                parents=True,
                exist_ok=False,
            )

            destination_dir = new_directory

            destination = (
                destination_dir / source.name
            )

            shutil.copyfile(
                source,
                destination
            )

            copied_hashes = calculate_hashes(
                destination
            )

            final_source_hashes = calculate_hashes(
                source
            )

            after = source.stat()

            if (
                copied_hashes != expected
                or final_source_hashes != expected
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or destination.stat().st_size
                != evidence["size_bytes"]
            ):

                raise ValueError(
                    "Evidence changed during "
                    "working-copy creation."
                )

            timestamp = datetime.now(
                timezone.utc
            ).isoformat()

            record = {
                "id": copy_id,
                "evidence_id": evidence_id,
                "case_id": evidence["case_id"],
                "filename": source.name,
                "stored_path": str(
                    destination.relative_to(
                        self.storage_dir
                    )
                ),
                "created_at": timestamp,
                "created_by": actor,
                "purpose": purpose,
                "size_bytes": destination.stat().st_size,
                "md5": copied_hashes["md5"],
                "sha1": copied_hashes["sha1"],
                "sha256": copied_hashes["sha256"],
            }

            with closing(
                get_connection(self.db_path)
            ) as connection:

                with connection:

                    connection.execute(
                        "BEGIN IMMEDIATE"
                    )

                    connection.execute(
                        """
                        INSERT INTO work_copies (
                            id,
                            evidence_id,
                            case_id,
                            filename,
                            stored_path,
                            created_at,
                            created_by,
                            purpose,
                            size_bytes,
                            md5,
                            sha1,
                            sha256
                        )
                        VALUES (
                            :id,
                            :evidence_id,
                            :case_id,
                            :filename,
                            :stored_path,
                            :created_at,
                            :created_by,
                            :purpose,
                            :size_bytes,
                            :md5,
                            :sha1,
                            :sha256
                        )
                        """,
                        record,
                    )

                    self.audit.append_event(
                        connection=connection,
                        event_type="WORK_COPY_CREATED",
                        actor=actor,
                        outcome="SUCCESS",
                        case_id=evidence["case_id"],
                        evidence_id=evidence_id,
                        details={
                            "work_copy_id": copy_id,
                            "filename": source.name,
                            "purpose": purpose,
                            "size_bytes": record["size_bytes"],
                            "hashes": copied_hashes,
                            "stored_path": record["stored_path"],
                            "actor_basis": actor_basis,
                        },
                    )

            return record

        except Exception as error:

            if destination_dir is not None:

                shutil.rmtree(
                    destination_dir,
                    ignore_errors=True
                )

            try:

                self.audit.record_event(
                    event_type="WORK_COPY_FAILED",
                    actor=actor,
                    outcome="FAILURE",
                    case_id=evidence["case_id"],
                    evidence_id=evidence_id,
                    details={
                        "purpose": purpose,
                        "error_type": type(error).__name__,
                        "error": str(error),
                        "actor_basis": actor_basis,
                    },
                )

            except Exception as audit_error:

                error.add_note(
                    "Audit logging also failed: "
                    + str(audit_error)
                )

            raise

    def get_work_copy(self, copy_id: str):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            row = connection.execute(
                """
                SELECT *
                FROM work_copies
                WHERE id = ?
                """,
                (copy_id,),
            ).fetchone()

            return dict(row) if row else None

    def list_work_copies(
        self,
        evidence_id: str
    ):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM work_copies
                WHERE evidence_id = ?
                ORDER BY created_at DESC
                """,
                (evidence_id,),
            ).fetchall()

            return [
                dict(row)
                for row in rows
            ]

    def get_work_copy_path(
        self,
        copy_id: str
    ) -> Path:

        record = self.get_work_copy(
            copy_id
        )

        if record is None:

            raise ValueError(
                "Working copy does not exist."
            )

        path = (
            self.storage_dir
            / record["stored_path"]
        ).resolve()

        if not path.is_relative_to(
            self.storage_dir
        ):

            raise ValueError(
                "Invalid working-copy path."
            )

        if not path.is_file():

            raise FileNotFoundError(
                "Working copy is missing."
            )

        return path

    def verify_work_copy(
        self,
        copy_id: str
    ) -> dict:

        record = self.get_work_copy(
            copy_id
        )

        if record is None:

            raise ValueError(
                "Working copy does not exist."
            )

        path = self.get_work_copy_path(
            copy_id
        )

        calculated = calculate_hashes(
            path
        )

        expected = {
            "md5": record["md5"],
            "sha1": record["sha1"],
            "sha256": record["sha256"],
        }

        comparison = {
            algorithm: (
                calculated[algorithm]
                == expected[algorithm]
            )
            for algorithm in expected
        }

        return {
            "verified": all(comparison.values()),
            "expected": expected,
            "calculated": calculated,
            "comparison": comparison,
        }
