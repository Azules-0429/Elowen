"""Composition root for the local Elowen desktop application."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject

from elowen.application.investigation_context import InvestigationContextStore
from elowen.application.document_service import DocumentService
from elowen.application.geospatial_service import GeospatialService
from elowen.application.multimedia_navigation import MultimediaNavigationService
from elowen.application.multimedia_service import MultimediaService
from elowen.application.operation_coordinator import OperationCoordinator
from elowen.core.audit_manager import AuditManager
from elowen.core.case_manager import CaseManager
from elowen.core.analysis_manager import AnalysisManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.infrastructure.repositories.multimedia_repository import MultimediaRepository


@dataclass(slots=True)
class ApplicationContainer:
    """One set of local managers and shared application coordination services."""

    cases: CaseManager
    evidence: EvidenceManager
    audit: AuditManager
    work_copies: WorkCopyManager
    context: InvestigationContextStore
    operations: OperationCoordinator
    multimedia_repository: MultimediaRepository
    multimedia_navigation: MultimediaNavigationService
    multimedia_service: MultimediaService
    document_service: DocumentService
    geospatial_service: GeospatialService

    @classmethod
    def compose(
        cls,
        *,
        parent: QObject | None = None,
        case_factory: Callable[[], CaseManager] = CaseManager,
        evidence_factory: Callable[[], EvidenceManager] = EvidenceManager,
        work_copy_factory: Callable[..., WorkCopyManager] = WorkCopyManager,
        pool=None,
    ) -> "ApplicationContainer":
        cases = case_factory()
        evidence = evidence_factory()
        audit = cases.audit
        evidence.audit = audit
        work_copies = work_copy_factory(
            db_path=cases.db_path,
            evidence_dir=evidence.storage_dir,
        )
        work_copies.audit = audit
        context = InvestigationContextStore(parent)
        operations = OperationCoordinator(
            parent=parent,
            pool=pool,
            context_provider=lambda: context.current,
        )
        multimedia_repository = MultimediaRepository(cases.db_path)
        multimedia_navigation = MultimediaNavigationService(
            cases.db_path, repository=multimedia_repository)
        multimedia_service = MultimediaService(cases.db_path, evidence, work_copies,
            repository=multimedia_repository)
        document_service = DocumentService(multimedia_service,
            context_provider=lambda: context.current, audit=audit)
        provenance = AnalysisManager(cases.db_path, evidence.storage_dir,
            work_copies.storage_dir)
        geospatial_service = GeospatialService(cases.db_path,
            provenance_verifier=provenance.verify_analysis_provenance,
            context_provider=lambda: context.current, audit=audit)
        return cls(cases, evidence, audit, work_copies, context, operations,
                   multimedia_repository, multimedia_navigation, multimedia_service,
                   document_service, geospatial_service)
