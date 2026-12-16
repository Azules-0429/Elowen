
import pytest

from elowen.core.case_manager import CaseManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.integrity import calculate_hashes


@pytest.fixture
def environment(tmp_path):

    db_path = tmp_path / "test_elowen.db"

    case_manager = CaseManager(db_path)

    case_id = case_manager.create_case(
        case_number="ELO-TEST-001",
        name="Operación Raíces",
        investigator="Investigador de prueba",
        analysis_date="2026-11-25",
        description="Investigación forense simulada."
    )

    evidence_manager = EvidenceManager(
        db_path=db_path,
        storage_dir=tmp_path / "evidence"
    )

    source = tmp_path / "chat.txt"

    source.write_text(
        "25/11/2026, 10:00 - Ana: Mensaje de prueba.",
        encoding="utf-8"
    )

    return evidence_manager, case_id, source


def import_sample(environment):

    manager, case_id, source = environment

    return manager.import_evidence(
        case_id=case_id,
        source_path=source,
        imported_by="Investigador de prueba"
    )


def test_import_evidence(environment):

    record = import_sample(environment)

    assert record["filename"] == "chat.txt"

    assert record["integrity_status"] == "VERIFIED"

    assert len(record["sha256"]) == 64


def test_original_preserved(environment):

    manager, case_id, source = environment

    before = calculate_hashes(source)

    record = import_sample(environment)

    copied_file = manager.get_stored_file(
        record["id"]
    )

    assert copied_file != source

    assert source.exists()

    assert calculate_hashes(source) == before

    assert calculate_hashes(copied_file) == before


def test_list_evidences(environment):

    manager, case_id, source = environment

    import_sample(environment)

    evidences = manager.list_evidences(case_id)

    assert len(evidences) == 1


def test_unique_evidence_ids(environment):

    first = import_sample(environment)
    second = import_sample(environment)

    assert first["id"] != second["id"]

    assert first["stored_path"] != second["stored_path"]


def test_verify_preserved_evidence(environment):

    manager, case_id, source = environment

    record = import_sample(environment)

    result = manager.verify_evidence(record["id"])

    assert result["verified"] is True

    assert result["status"] == "VERIFIED"


def test_detect_modified_copy(environment):

    manager, case_id, source = environment

    record = import_sample(environment)

    copied_file = manager.get_stored_file(
        record["id"]
    )

    copied_file.write_bytes(b"Altered evidence")

    result = manager.verify_evidence(record["id"])

    assert result["verified"] is False

    assert result["status"] == "MODIFIED"

    stored = manager.get_evidence(record["id"])

    assert stored["sha256"] == record["sha256"]

    assert stored["integrity_status"] == "MODIFIED"


def test_detect_missing_copy(environment):

    manager, case_id, source = environment

    record = import_sample(environment)

    copied_file = manager.get_stored_file(
        record["id"]
    )

    copied_file.unlink()

    result = manager.verify_evidence(record["id"])

    assert result["status"] == "MISSING"

    assert result["verified"] is False


def test_invalid_case(environment):

    manager, case_id, source = environment

    with pytest.raises(ValueError):
        manager.import_evidence(
            case_id=99999,
            source_path=source,
            imported_by="Investigador"
        )


def test_unsupported_file(environment):

    manager, case_id, source = environment

    unsupported = source.parent / "unknown.xyz"

    unsupported.write_bytes(b"Test")

    with pytest.raises(ValueError):
        manager.import_evidence(
            case_id=case_id,
            source_path=unsupported,
            imported_by="Investigador"
        )


def test_missing_investigator(environment):

    manager, case_id, source = environment

    with pytest.raises(ValueError):
        manager.import_evidence(
            case_id=case_id,
            source_path=source,
            imported_by=""
        )
