
import sqlite3

from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from elowen.config import DATABASE_PATH

from elowen.database.connection import (
    get_connection,
)

from elowen.core.audit_manager import (
    AuditManager,
)


class CaseManager:

    def __init__(
        self,
        db_path: Path = DATABASE_PATH
    ):

        self.db_path = Path(db_path)

        self.audit = AuditManager(
            self.db_path
        )

    def create_case(
        self,
        case_number: str,
        name: str,
        investigator: str,
        analysis_date: str,
        description: str,
        evidence_type: str = "WhatsApp",
        observations: str = "",
    ) -> int:

        required_fields = {
            "Número de caso": case_number,
            "Nombre": name,
            "Investigador": investigator,
            "Fecha del análisis": analysis_date,
            "Descripción": description,
            "Tipo de evidencia": evidence_type,
        }

        for field, value in required_fields.items():
            if not isinstance(value, str):
                raise ValueError(f"El campo {field} debe ser texto.")
        if observations is not None and not isinstance(observations, str):
            raise ValueError("El campo Observaciones debe ser texto o None.")

        case_number = case_number.strip()
        name = name.strip()
        investigator = investigator.strip()
        analysis_date = analysis_date.strip()
        description = description.strip()
        evidence_type = evidence_type.strip()
        observations = observations.strip() if observations is not None else ""

        for field, value in required_fields.items():

            if not value:

                raise ValueError(
                    f"El campo {field} es obligatorio."
                )

        try:

            parsed_date = date.fromisoformat(
                analysis_date
            )

            analysis_date = parsed_date.isoformat()

        except ValueError as error:

            raise ValueError(
                "La fecha debe tener el formato YYYY-MM-DD."
            ) from error

        timestamp = datetime.now(
            timezone.utc
        ).isoformat()

        try:

            with closing(
                get_connection(self.db_path)
            ) as connection:

                with connection:

                    connection.execute(
                        "BEGIN IMMEDIATE"
                    )

                    cursor = connection.execute(
                        """
                        INSERT INTO cases (
                            case_number,
                            name,
                            investigator,
                            analysis_date,
                            evidence_type,
                            description,
                            observations,
                            status,
                            created_at,
                            updated_at
                        )
                        VALUES (
                            ?, ?, ?, ?, ?, ?, ?,
                            'OPEN', ?, ?
                        )
                        """,
                        (
                            case_number,
                            name,
                            investigator,
                            analysis_date,
                            evidence_type,
                            description,
                            observations,
                            timestamp,
                            timestamp,
                        )
                    )

                    case_id = cursor.lastrowid

                    self.audit.append_event(
                        connection=connection,
                        event_type="CASE_CREATED",
                        actor=investigator,
                        outcome="SUCCESS",
                        case_id=case_id,
                        details={
                            "case_number": case_number,
                            "evidence_type": evidence_type,
                            "status": "OPEN",
                            "actor_basis": "DECLARED_NAME",
                        },
                    )

                    return case_id

        except sqlite3.IntegrityError as error:

            if "cases.case_number" in str(error):

                raise ValueError(
                    "El número de caso ya existe."
                ) from error

            raise

    def get_case(self, case_id: int):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            row = connection.execute(
                """
                SELECT *
                FROM cases
                WHERE id = ?
                """,
                (case_id,)
            ).fetchone()

            return dict(row) if row else None

    def list_cases(self):

        with closing(
            get_connection(self.db_path)
        ) as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM cases
                ORDER BY created_at DESC
                """
            ).fetchall()

            return [
                dict(row)
                for row in rows
            ]
