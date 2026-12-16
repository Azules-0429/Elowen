
import json
import pytest

from elowen.core.audit_manager import AuditManager
from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager


@pytest.fixture
def environment(tmp_path):

    db_path = tmp_path / "integration.db"

    cases = CaseManager(db_path)

    evidences = EvidenceManager(
        db_path=db_path,
        storage_dir=tmp_path / "evidence"
    )

    audit = AuditManager(db_path)

    case_id = cases.create_case(
        case_number="AUDIT-TEST-001",
        name="Audit integration test",
        investigator="Investigator A",
        analysis_date="2026-11-26",
        description="Synthetic forensic validation"
    )

    source = tmp_path / "sample.txt"

    source.write_text(
        "Synthetic WhatsApp evidence",
        encoding="utf-8"
    )

    return {
        "cases": cases,
        "evidences": evidences,
        "audit": audit,
        "case_id": case_id,
        "source": source,
    }


def import_sample(environment):

    return environment["evidences"].import_evidence(
        case_id=environment["case_id"],
        source_path=environment["source"],
        imported_by="Investigator A",
    )


def test_case_creation_is_audited(environment):

    events = environment["audit"].list_events(
        event_type="CASE_CREATED"
    )

    assert len(events) == 1

    assert events[0]["actor"] == "Investigator A"

    assert events[0]["case_id"] == environment["case_id"]

    assert events[0]["outcome"] == "SUCCESS"


def test_evidence_import_is_audited(environment):

    evidence = import_sample(environment)

    events = environment["audit"].list_events(
        evidence_id=evidence["id"],
        event_type="EVIDENCE_IMPORTED",
    )

    assert len(events) == 1

    details = json.loads(
        events[0]["details_json"]
    )

    assert details["source_hashes"]["sha256"] == evidence["sha256"]

    assert details["preserved_hashes"]["sha256"] == evidence["sha256"]


def test_integrity_verification_is_audited(environment):

    evidence = import_sample(environment)

    environment["evidences"].verify_evidence(
        evidence["id"],
        actor="Investigator B"
    )

    events = environment["audit"].list_events(
        evidence_id=evidence["id"],
        event_type="INTEGRITY_VERIFIED",
    )

    assert len(events) == 1

    assert events[0]["actor"] == "Investigator B"

    assert events[0]["outcome"] == "SUCCESS"


def test_modified_evidence_is_audited(environment):

    evidence = import_sample(environment)

    manager = environment["evidences"]

    path = manager.get_stored_file(
        evidence["id"]
    )

    path.write_bytes(
        b"Modified synthetic evidence"
    )

    result = manager.verify_evidence(
        evidence["id"],
        actor="Investigator B"
    )

    events = environment["audit"].list_events(
        evidence_id=evidence["id"],
        event_type="INTEGRITY_MODIFIED",
    )

    assert result["status"] == "MODIFIED"

    assert len(events) == 1

    assert events[0]["outcome"] == "WARNING"

    details = json.loads(
        events[0]["details_json"]
    )

    assert (
        details["expected_hashes"]["sha256"]
        != details["calculated_hashes"]["sha256"]
    )

    assert details["previous_status"] == "VERIFIED"

    assert details["current_status"] == "MODIFIED"


def test_missing_evidence_is_audited(environment):

    evidence = import_sample(environment)

    manager = environment["evidences"]

    path = manager.get_stored_file(
        evidence["id"]
    )

    path.unlink()

    result = manager.verify_evidence(
        evidence["id"],
        actor="Investigator B"
    )

    events = environment["audit"].list_events(
        evidence_id=evidence["id"],
        event_type="INTEGRITY_MISSING",
    )

    assert result["status"] == "MISSING"

    assert len(events) == 1

    assert events[0]["outcome"] == "WARNING"


def test_failed_import_is_audited(environment):

    source = environment["source"].parent / "unknown.xyz"

    source.write_bytes(
        b"Unsupported synthetic evidence"
    )

    with pytest.raises(ValueError):

        environment["evidences"].import_evidence(
            case_id=environment["case_id"],
            source_path=source,
            imported_by="Investigator A"
        )

    events = environment["audit"].list_events(
        event_type="EVIDENCE_IMPORT_FAILED"
    )

    assert len(events) == 1

    assert events[0]["outcome"] == "FAILURE"

    assert events[0]["evidence_id"] is None


def test_complete_audit_chain(environment):

    evidence = import_sample(environment)

    environment["evidences"].verify_evidence(
        evidence["id"],
        actor="Investigator B"
    )

    result = environment["audit"].verify_chain()

    assert result["valid"] is True

    assert result["events_checked"] == 3


def test_verification_history_is_preserved(environment):

    evidence = import_sample(environment)

    manager = environment["evidences"]

    manager.verify_evidence(
        evidence["id"],
        actor="Investigator A"
    )

    stored = manager.get_stored_file(
        evidence["id"]
    )

    stored.write_bytes(
        b"Modified synthetic evidence"
    )

    manager.verify_evidence(
        evidence["id"],
        actor="Investigator B"
    )

    events = environment["audit"].list_events(
        evidence_id=evidence["id"]
    )

    assert len(events) == 3

    assert events[0]["event_type"] == "INTEGRITY_MODIFIED"

    assert events[1]["event_type"] == "INTEGRITY_VERIFIED"

    assert events[2]["event_type"] == "EVIDENCE_IMPORTED"

    assert environment["audit"].verify_chain()["valid"] is True


def test_case_rollback_when_audit_fails(
    environment,
    monkeypatch
):

    manager = environment["cases"]

    def fail(*args, **kwargs):

        raise RuntimeError(
            "Simulated audit failure"
        )

    monkeypatch.setattr(
        manager.audit,
        "append_event",
        fail
    )

    with pytest.raises(RuntimeError):

        manager.create_case(
            case_number="AUDIT-ROLLBACK-001",
            name="Rollback test",
            investigator="Investigator A",
            analysis_date="2026-11-26",
            description="Rollback validation"
        )

    cases = manager.list_cases()

    assert len(cases) == 1

    assert cases[0]["case_number"] == "AUDIT-TEST-001"


def test_import_rollback_when_audit_fails(
    environment,
    monkeypatch
):

    manager = environment["evidences"]

    def fail(*args, **kwargs):

        raise RuntimeError(
            "Simulated audit failure"
        )

    monkeypatch.setattr(
        manager.audit,
        "append_event",
        fail
    )

    with pytest.raises(RuntimeError):

        import_sample(environment)

    records = manager.list_evidences(
        environment["case_id"]
    )

    assert records == []

    assert list(
        manager.storage_dir.rglob("sample.txt")
    ) == []


def test_verification_rollback_when_audit_fails(
    environment,
    monkeypatch
):

    evidence = import_sample(environment)

    manager = environment["evidences"]

    stored = manager.get_stored_file(
        evidence["id"]
    )

    stored.write_bytes(
        b"Modified synthetic evidence"
    )

    def fail(*args, **kwargs):

        raise RuntimeError(
            "Simulated audit failure"
        )

    monkeypatch.setattr(
        manager.audit,
        "append_event",
        fail
    )

    with pytest.raises(RuntimeError):

        manager.verify_evidence(
            evidence["id"],
            actor="Investigator B"
        )

    record = manager.get_evidence(
        evidence["id"]
    )

    assert record["integrity_status"] == "VERIFIED"

    assert (
        record["last_verified_at"]
        == evidence["last_verified_at"]
    )
