
import pytest

from elowen.core.case_manager import CaseManager


@pytest.fixture
def manager(tmp_path):
    return CaseManager(tmp_path / "test_elowen.db")


def create_sample_case(manager):
    return manager.create_case(
        case_number="ELO-2026-001",
        name="Investigación de WhatsApp",
        investigator="Investigador de prueba",
        analysis_date="2026-11-25",
        description="Caso forense simulado."
    )


def test_create_case(manager):
    case_id = create_sample_case(manager)
    assert case_id > 0


def test_get_case(manager):
    case_id = create_sample_case(manager)
    case = manager.get_case(case_id)

    assert case["case_number"] == "ELO-2026-001"
    assert case["evidence_type"] == "WhatsApp"
    assert case["status"] == "OPEN"


def test_list_cases(manager):
    create_sample_case(manager)

    cases = manager.list_cases()

    assert len(cases) == 1


def test_duplicate_case_number(manager):
    create_sample_case(manager)

    with pytest.raises(ValueError):
        create_sample_case(manager)


def test_empty_required_field(manager):
    with pytest.raises(ValueError):
        manager.create_case(
            case_number="",
            name="Caso de prueba",
            investigator="Investigador",
            analysis_date="2026-11-25",
            description="Prueba de validación."
        )


def test_invalid_date(manager):
    with pytest.raises(ValueError):
        manager.create_case(
            case_number="ELO-002",
            name="Caso de prueba",
            investigator="Investigador",
            analysis_date="2026-99-99",
            description="Fecha incorrecta."
        )


def test_case_not_found(manager):
    assert manager.get_case(999) is None


def test_case_persistence(manager):
    case_id = create_sample_case(manager)

    reopened = CaseManager(manager.db_path)

    assert reopened.get_case(case_id) is not None
