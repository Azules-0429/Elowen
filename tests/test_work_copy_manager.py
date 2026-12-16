
import pytest
import getpass
import json

from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.core.integrity import calculate_hashes
from elowen.core.audit_manager import AuditManager


@pytest.fixture
def environment(tmp_path):

    db_path = tmp_path / "work_copy_test.db"

    cases = CaseManager(db_path)

    case_id = cases.create_case(
        case_number="WORK-TEST-001",
        name="Working copy validation",
        investigator="Investigator A",
        analysis_date="2026-11-26",
        description="Synthetic forensic test",
    )

    evidence_dir = tmp_path / "evidence"
    work_dir = tmp_path / "workcopies"

    evidences = EvidenceManager(
        db_path=db_path,
        storage_dir=evidence_dir,
    )

    source = tmp_path / "sample.txt"

    source.write_text(
        "Synthetic WhatsApp conversation",
        encoding="utf-8"
    )

    evidence = evidences.import_evidence(
        case_id=case_id,
        source_path=source,
        imported_by="Investigator A",
    )

    manager = WorkCopyManager(
        db_path=db_path,
        evidence_dir=evidence_dir,
        storage_dir=work_dir,
    )

    return {
        "manager": manager,
        "evidences": evidences,
        "evidence": evidence,
        "source": source,
        "audit": AuditManager(db_path),
    }


def create_sample_copy(environment):

    return environment["manager"].create_work_copy(
        evidence_id=environment["evidence"]["id"],
        actor="Investigator B",
    )


def test_create_work_copy(environment):

    record = create_sample_copy(
        environment
    )

    evidence = environment["evidence"]

    assert record["evidence_id"] == evidence["id"]

    assert record["sha256"] == evidence["sha256"]

    assert record["created_by"] == "Investigator B"

    assert len(record["id"]) == 32


def test_work_copy_has_independent_path(
    environment
):

    record = create_sample_copy(
        environment
    )

    manager = environment["manager"]

    working_path = manager.get_work_copy_path(
        record["id"]
    )

    preserved_path = (
        environment["evidences"].get_stored_file(
            environment["evidence"]["id"]
        )
    )

    assert working_path != preserved_path

    assert working_path != environment["source"]

    assert working_path.is_relative_to(
        manager.storage_dir
    )


def test_work_copy_hashes(environment):

    record = create_sample_copy(
        environment
    )

    path = environment["manager"].get_work_copy_path(
        record["id"]
    )

    hashes = calculate_hashes(path)

    expected = {
        key: environment["evidence"][key]
        for key in ("md5", "sha1", "sha256")
    }

    assert hashes == expected


def test_original_and_preserved_unchanged(
    environment
):

    original = environment["source"]

    preserved = (
        environment["evidences"].get_stored_file(
            environment["evidence"]["id"]
        )
    )

    original_hashes = calculate_hashes(
        original
    )

    preserved_hashes = calculate_hashes(
        preserved
    )

    record = create_sample_copy(
        environment
    )

    working_path = (
        environment["manager"].get_work_copy_path(
            record["id"]
        )
    )

    working_path.write_bytes(
        b"Modified working copy"
    )

    assert calculate_hashes(original) == original_hashes

    assert calculate_hashes(preserved) == preserved_hashes


def test_reject_modified_evidence(environment):

    preserved = (
        environment["evidences"].get_stored_file(
            environment["evidence"]["id"]
        )
    )

    preserved.write_bytes(
        b"Modified preserved evidence"
    )

    with pytest.raises(
        ValueError,
        match="MODIFIED"
    ):

        create_sample_copy(environment)

    records = environment["manager"].list_work_copies(
        environment["evidence"]["id"]
    )

    assert records == []


def test_reject_missing_evidence(environment):

    preserved = (
        environment["evidences"].get_stored_file(
            environment["evidence"]["id"]
        )
    )

    preserved.unlink()

    with pytest.raises(
        ValueError,
        match="MISSING"
    ):

        create_sample_copy(environment)


def test_unique_work_copy_ids(environment):

    first = create_sample_copy(
        environment
    )

    second = create_sample_copy(
        environment
    )

    assert first["id"] != second["id"]

    assert first["stored_path"] != second["stored_path"]


def test_list_work_copies(environment):

    create_sample_copy(environment)
    create_sample_copy(environment)

    records = environment["manager"].list_work_copies(
        environment["evidence"]["id"]
    )

    assert len(records) == 2


def test_verify_work_copy(environment):

    record = create_sample_copy(
        environment
    )

    result = environment["manager"].verify_work_copy(
        record["id"]
    )

    assert result["verified"] is True


def test_detect_modified_work_copy(environment):

    record = create_sample_copy(
        environment
    )

    path = environment["manager"].get_work_copy_path(
        record["id"]
    )

    path.write_bytes(
        b"Altered working copy"
    )

    result = environment["manager"].verify_work_copy(
        record["id"]
    )

    assert result["verified"] is False


def test_creation_is_audited(environment):

    record = create_sample_copy(
        environment
    )

    events = environment["audit"].list_events(
        evidence_id=record["evidence_id"],
        event_type="WORK_COPY_CREATED",
    )

    assert len(events) == 1

    assert events[0]["outcome"] == "SUCCESS"

    assert environment["audit"].verify_chain()["valid"]


def test_os_account_basis_is_explicitly_recorded(environment):
    record = environment["manager"].create_work_copy(
        evidence_id=environment["evidence"]["id"],
        actor=None,
        actor_basis="OS_ACCOUNT",
    )
    events = environment["audit"].list_events(
        evidence_id=record["evidence_id"],
        event_type="WORK_COPY_CREATED",
    )
    assert events[0]["actor"] == getpass.getuser()
    assert json.loads(events[0]["details_json"])["actor_basis"] == "OS_ACCOUNT"


def test_rejection_is_audited(environment):

    preserved = (
        environment["evidences"].get_stored_file(
            environment["evidence"]["id"]
        )
    )

    preserved.write_bytes(
        b"Altered evidence"
    )

    with pytest.raises(ValueError):

        create_sample_copy(environment)

    events = environment["audit"].list_events(
        event_type="WORK_COPY_FAILED"
    )

    assert len(events) == 1

    assert events[0]["outcome"] == "FAILURE"


def test_empty_actor(environment):

    with pytest.raises(ValueError):

        environment["manager"].create_work_copy(
            evidence_id=environment["evidence"]["id"],
            actor="",
        )


def test_unknown_evidence(environment):

    with pytest.raises(ValueError):

        environment["manager"].create_work_copy(
            evidence_id="unknown",
            actor="Investigator B",
        )


def test_work_copy_persistence(environment):

    record = create_sample_copy(
        environment
    )

    current = environment["manager"]

    restored = WorkCopyManager(
        db_path=current.db_path,
        evidence_dir=(
            current.evidence_manager.storage_dir
        ),
        storage_dir=current.storage_dir,
    )

    assert restored.get_work_copy(
        record["id"]
    ) == record


def test_work_copy_rollback_on_audit_error(
    environment,
    monkeypatch
):

    manager = environment["manager"]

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

        create_sample_copy(environment)

    records = manager.list_work_copies(
        environment["evidence"]["id"]
    )

    assert records == []

    assert list(
        manager.storage_dir.rglob("sample.txt")
    ) == []


def test_reject_overlapping_storage(
    environment
):

    manager = environment["manager"]

    evidence_dir = (
        manager.evidence_manager.storage_dir
    )

    with pytest.raises(ValueError):

        WorkCopyManager(
            db_path=manager.db_path,
            evidence_dir=evidence_dir,
            storage_dir=evidence_dir / "workcopies",
        )
