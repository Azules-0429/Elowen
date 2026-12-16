
import pytest

from contextlib import closing

from elowen.core.audit_manager import (
    AuditManager,
    GENESIS_HASH,
    calculate_event_hash,
)

from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager

from elowen.database.connection import (
    get_connection,
)


@pytest.fixture
def manager(tmp_path):

    return AuditManager(
        tmp_path / "audit_test.db"
    )


def sample_event(manager, actor="Test investigator"):

    return manager.record_event(
        event_type="AUDIT_BASELINE",
        actor=actor,
        outcome="SUCCESS",
        details={
            "purpose": "Automated test"
        }
    )


def test_empty_chain(manager):

    result = manager.verify_chain()

    assert result["valid"] is True

    assert result["events_checked"] == 0

    assert result["head_hash"] == GENESIS_HASH


def test_record_event(manager):

    event = sample_event(manager)

    assert event["event_type"] == "AUDIT_BASELINE"

    assert event["outcome"] == "SUCCESS"

    assert len(event["event_id"]) == 32

    assert len(event["event_hash"]) == 64

    assert event["timestamp_utc"].endswith("+00:00")


def test_genesis_hash(manager):

    event = sample_event(manager)

    assert event["previous_hash"] == GENESIS_HASH


def test_hash_calculation(manager):

    event = sample_event(manager)

    assert calculate_event_hash(event) == event["event_hash"]


def test_event_retrieval(manager):

    created = sample_event(manager)

    stored = manager.get_event(
        created["event_id"]
    )

    assert stored == created


def test_hash_chain_linking(manager):

    first = sample_event(manager)

    second = sample_event(manager)

    assert second["previous_hash"] == first["event_hash"]

    assert second["event_hash"] != first["event_hash"]


def test_valid_chain(manager):

    for _ in range(5):

        sample_event(manager)

    result = manager.verify_chain()

    assert result["valid"] is True

    assert result["events_checked"] == 5


def test_chain_detects_modified_event(manager):

    event = sample_event(manager)

    with closing(
        get_connection(manager.db_path)
    ) as connection:

        with connection:

            connection.execute(
                """
                UPDATE audit_events
                SET actor = ?
                WHERE event_id = ?
                """,
                (
                    "Modified investigator",
                    event["event_id"],
                )
            )

    result = manager.verify_chain()

    assert result["valid"] is False

    assert result["reason"] == "HASH_MISMATCH"

    assert result["invalid_event"] == event["event_id"]


def test_chain_detects_deleted_event(manager):

    sample_event(manager)

    second = sample_event(manager)

    sample_event(manager)

    with closing(
        get_connection(manager.db_path)
    ) as connection:

        with connection:

            connection.execute(
                """
                DELETE FROM audit_events
                WHERE event_id = ?
                """,
                (second["event_id"],)
            )

    result = manager.verify_chain()

    assert result["valid"] is False

    assert result["reason"] == "SEQUENCE_MISMATCH"


def test_chain_detects_deleted_last_event(manager):

    sample_event(manager)

    last = sample_event(manager)

    with closing(
        get_connection(manager.db_path)
    ) as connection:

        with connection:

            connection.execute(
                """
                DELETE FROM audit_events
                WHERE event_id = ?
                """,
                (last["event_id"],)
            )

    result = manager.verify_chain()

    assert result["valid"] is False

    assert result["reason"] == "SEQUENCE_MISMATCH"


def test_event_filtering(manager):

    sample_event(manager)

    manager.record_event(
        event_type="INTEGRITY_MODIFIED",
        actor="Test investigator",
        outcome="WARNING",
    )

    events = manager.list_events(
        outcome="WARNING"
    )

    assert len(events) == 1

    assert events[0]["event_type"] == "INTEGRITY_MODIFIED"


def test_invalid_event_type(manager):

    with pytest.raises(ValueError):

        manager.record_event(
            event_type="INVALID_EVENT",
            actor="Test investigator",
        )


def test_invalid_outcome(manager):

    with pytest.raises(ValueError):

        manager.record_event(
            event_type="AUDIT_BASELINE",
            actor="Test investigator",
            outcome="UNKNOWN",
        )


def test_empty_actor(manager):

    with pytest.raises(ValueError):

        sample_event(
            manager,
            actor=""
        )


def test_persistence(manager):

    event = sample_event(manager)

    restored = AuditManager(
        manager.db_path
    )

    assert restored.get_event(
        event["event_id"]
    ) == event

    assert restored.verify_chain()["valid"] is True


def test_invalid_case(manager):

    with pytest.raises(ValueError):

        manager.record_event(
            event_type="CASE_CREATED",
            actor="Test investigator",
            case_id=99999,
        )


def test_evidence_case_relationship(manager, tmp_path):

    cases = CaseManager(manager.db_path)

    first_case = cases.create_case(
        case_number="TEST-001",
        name="First test",
        investigator="Test investigator",
        analysis_date="2026-11-26",
        description="Synthetic validation",
    )

    second_case = cases.create_case(
        case_number="TEST-002",
        name="Second test",
        investigator="Test investigator",
        analysis_date="2026-11-26",
        description="Synthetic validation",
    )

    source = tmp_path / "sample.txt"

    source.write_text(
        "Synthetic evidence",
        encoding="utf-8"
    )

    evidences = EvidenceManager(
        db_path=manager.db_path,
        storage_dir=tmp_path / "evidence",
    )

    evidence = evidences.import_evidence(
        case_id=first_case,
        source_path=source,
        imported_by="Test investigator",
    )

    with pytest.raises(ValueError):

        manager.record_event(
            event_type="EVIDENCE_IMPORTED",
            actor="Test investigator",
            case_id=second_case,
            evidence_id=evidence["id"],
        )

    event = manager.record_event(
        event_type="EVIDENCE_IMPORTED",
        actor="Test investigator",
        evidence_id=evidence["id"],
    )

    assert event["case_id"] == first_case


def test_transaction_rollback(manager):

    with pytest.raises(RuntimeError):

        with closing(
            get_connection(manager.db_path)
        ) as connection:

            with connection:

                connection.execute(
                    "BEGIN IMMEDIATE"
                )

                manager.append_event(
                    connection=connection,
                    event_type="AUDIT_BASELINE",
                    actor="Test investigator",
                )

                raise RuntimeError(
                    "Simulated operation failure"
                )

    assert manager.list_events() == []

    assert manager.verify_chain()["valid"] is True
