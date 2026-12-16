"""Context-bound, read-only access to inventoried document attachments."""

from __future__ import annotations

from hashlib import sha256

from elowen.analysis.documents import (DocumentAnalysis, DocumentFormat,
    DocumentLimits, DocumentViewerData, analyze_document)
from elowen.domain.contracts import InvestigationContext
from elowen.infrastructure.repositories.document_repository import DocumentRepository


class DocumentService:
    """Use the existing verified attachment reader; never accept arbitrary paths."""

    def __init__(self, source_reader, *, limits=DocumentLimits(),
                 context_provider=None, audit=None):
        self.source_reader = source_reader
        self.limits = limits
        self.context_provider = context_provider
        self.audit = audit
        db_path = getattr(source_reader, "db_path", None)
        self.repository = DocumentRepository(db_path) if db_path is not None else None

    def list_document_inventory(self, context: InvestigationContext):
        """Read persisted inventory metadata only; never opens ZIP member bytes."""
        _validate_inventory_context(context)
        if not self._context_is_current(context):
            return ()
        records = self.source_reader.list_analysis_attachments(
            case_id=int(context.case_id), evidence_id=context.evidence_id,
            work_copy_id=context.work_copy_id, analysis_id=context.analysis_id)
        if not self._context_is_current(context):
            return ()
        return tuple(record for record in records
                     if record.media_type == "DOCUMENT")

    def list_history(self, context: InvestigationContext, attachment_id: str):
        _validate_context(context, attachment_id, actor="history")
        if self.repository is None or not self._context_is_current(context):
            return ()
        return self.repository.list_history(case_id=int(context.case_id),
            evidence_id=context.evidence_id, work_copy_id=context.work_copy_id,
            analysis_id=context.analysis_id, attachment_id=attachment_id)

    def list_unresolved_references(self, context: InvestigationContext):
        _validate_inventory_context(context)
        if not self._context_is_current(context):
            return ()
        rows = self.source_reader.repository.list_unresolved_document_references(
            analysis_id=context.analysis_id)
        if not self._context_is_current(context):
            return ()
        return tuple(dict(row) for row in rows)

    def inspect_attachment(self, context: InvestigationContext, attachment_id: str,
                           *, actor: str, cancel_event=None, persist=True) -> DocumentAnalysis:
        _validate_context(context, attachment_id, actor)
        audit_context = {"analysis_id": context.analysis_id,
            "work_copy_id": context.work_copy_id, "attachment_id": attachment_id}
        self._audit("DOCUMENT_ANALYSIS_REQUESTED", actor, "SUCCESS", context, audit_context)
        try:
            result = self._inspect(context, attachment_id, actor, cancel_event, persist=persist)
            self._audit("DOCUMENT_FORMAT_DETECTED", actor, "SUCCESS", context,
                {**audit_context, "sha256": result.source_sha256,
                 "format": result.detected_format.value, "status": result.status.value})
            return result
        except InterruptedError:
            self._audit("DOCUMENT_OPERATION_CANCELLED", actor, "WARNING", context, audit_context)
            raise
        except (ValueError, TypeError) as error:
            self._audit("DOCUMENT_REJECTED", actor, "WARNING", context,
                {**audit_context, "reason_code": type(error).__name__})
            raise
        except Exception as error:
            self._audit("DOCUMENT_ANALYSIS_FAILED", actor, "FAILURE", context,
                {**audit_context, "error_type": type(error).__name__})
            raise

    def submit_inspection(self, coordinator, context: InvestigationContext,
                          attachment_id: str, *, actor: str, owner_id: str):
        """Submit through the shared coordinator; the caller routes only matching results."""
        _validate_context(context, attachment_id, actor)
        if not owner_id or not isinstance(owner_id, str):
            raise ValueError("A stable operation owner is required.")
        key = f"document:{context.case_id}:{context.evidence_id}:{context.work_copy_id}:{context.analysis_id}:{attachment_id}"
        return coordinator.submit(key, lambda cancel: self.inspect_attachment(
                context, attachment_id, actor=actor, cancel_event=cancel),
            operation_type="DOCUMENT_INSPECTION", component="DocumentService",
            channel="analysis", owner_id=owner_id, context=context.as_dict(),
            idempotency_key=key, cancel_aware=True,
            resource_keys=(f"document:{context.case_id}:{attachment_id}",),
            precondition=lambda: self._context_is_current(context))

    def inspect_attachment_for_viewer(self, context: InvestigationContext,
                                      attachment_id: str, *, actor: str,
                                      cancel_event=None) -> DocumentViewerData:
        """Return analysis plus a temporary, separately reverified in-memory payload."""
        try:
            analysis = self.inspect_attachment(context, attachment_id, actor=actor,
                                               cancel_event=cancel_event, persist=False)
            _check_cancel(cancel_event)
            source = self.source_reader.read_verified_document_attachment(
                case_id=int(context.case_id), evidence_id=context.evidence_id,
                work_copy_id=context.work_copy_id, analysis_id=context.analysis_id,
                attachment_id=attachment_id, actor=actor,
                max_document_bytes=self.limits.max_document_bytes)
            _check_cancel(cancel_event)
            if (source.sha256 != analysis.source_sha256 or source.payload is None
                    or len(source.payload) != analysis.size_bytes
                    or sha256(source.payload).hexdigest() != analysis.source_sha256
                    or not self._context_is_current(context)):
                raise ValueError("Verified viewer payload no longer matches the inspected source/context.")
            if self.repository is not None:
                self._persist_result(analysis, actor=actor, context=context)
            return DocumentViewerData(analysis, source.payload)
        except InterruptedError:
            self._audit("DOCUMENT_OPERATION_CANCELLED", actor, "WARNING", context,
                {"analysis_id": context.analysis_id, "work_copy_id": context.work_copy_id,
                 "attachment_id": attachment_id})
            raise
        except Exception as error:
            self._audit("DOCUMENT_ANALYSIS_FAILED", actor, "FAILURE", context,
                {"analysis_id": context.analysis_id, "work_copy_id": context.work_copy_id,
                 "attachment_id": attachment_id, "error_type": type(error).__name__})
            raise

    def submit_viewer_inspection(self, coordinator, context: InvestigationContext,
                                 attachment_id: str, *, actor: str, owner_id: str):
        _validate_context(context, attachment_id, actor)
        if not owner_id or not isinstance(owner_id, str):
            raise ValueError("A stable operation owner is required.")
        key = f"document-viewer:{context.case_id}:{context.evidence_id}:{context.work_copy_id}:{context.analysis_id}:{attachment_id}"
        return coordinator.submit(key, lambda cancel: self.inspect_attachment_for_viewer(
                context, attachment_id, actor=actor, cancel_event=cancel),
            operation_type="DOCUMENT_VIEWER_INSPECTION", component="DocumentService",
            channel="analysis", owner_id=owner_id, context=context.as_dict(),
            idempotency_key=key, cancel_aware=True,
            resource_keys=(f"document:{context.case_id}:{attachment_id}",),
            precondition=lambda: self._context_is_current(context))

    @staticmethod
    def result_matches_context(operation_result, *, context, owner_id, attachment_id):
        """Guard the GUI publication boundary using coordinator-owned snapshots."""
        return (operation_result is not None and operation_result.owner_id == owner_id
            and operation_result.operation_type in {"DOCUMENT_INSPECTION", "DOCUMENT_VIEWER_INSPECTION"}
            and operation_result.context == context
            and operation_result.key.endswith(f":{attachment_id}")
            and operation_result.state.value == "SUCCEEDED"
            and isinstance(operation_result.value, (DocumentAnalysis, DocumentViewerData)))

    def _inspect(self, context, attachment_id, actor, cancel_event, *, persist=True):
        _check_cancel(cancel_event)
        if not self._context_is_current(context):
            raise ValueError("Investigation context changed before document access.")
        source = self.source_reader.read_verified_document_attachment(
            case_id=int(context.case_id), evidence_id=context.evidence_id,
            work_copy_id=context.work_copy_id, analysis_id=context.analysis_id,
            attachment_id=attachment_id, actor=actor,
            max_document_bytes=self.limits.max_document_bytes)
        _check_cancel(cancel_event)
        if (source.case_id != int(context.case_id) or source.evidence_id != context.evidence_id
                or source.work_copy_id != context.work_copy_id or source.analysis_id != context.analysis_id
                or source.attachment_id != attachment_id or source.media_type != "DOCUMENT"):
            raise ValueError("Verified source does not match the requested document context.")
        if len(source.payload) > self.limits.max_document_bytes:
            raise ValueError("Document byte limit exceeded.")
        digest = sha256(source.payload).hexdigest()
        if digest != source.sha256 or len(source.payload) != source.size_bytes:
            raise ValueError("Document payload failed its recorded integrity check.")
        _check_cancel(cancel_event)
        detected_format, status, sections, tables, metadata, warnings = analyze_document(
            source.payload, source.original_name, limits=self.limits)
        _check_cancel(cancel_event)
        self.source_reader.verify_source_after_processing(source, actor)
        if not self._context_is_current(context):
            raise ValueError("Investigation context changed during document processing.")
        _check_cancel(cancel_event)
        references = ()
        if hasattr(self.source_reader, "list_analysis_attachments"):
            inventory_record = next((record for record in self.source_reader.list_analysis_attachments(
                case_id=source.case_id, evidence_id=source.evidence_id,
                work_copy_id=source.work_copy_id, analysis_id=source.analysis_id)
                if record.attachment_id == source.attachment_id), None)
            references = inventory_record.references if inventory_record else ()
        result = DocumentAnalysis(case_id=source.case_id, evidence_id=source.evidence_id,
            work_copy_id=source.work_copy_id, analysis_id=source.analysis_id,
            attachment_id=source.attachment_id, original_name=source.original_name,
            member_path=source.original_name, declared_extension=source.original_name.rsplit(".", 1)[-1].lower(),
            detected_format=detected_format,
            source_sha256=digest, size_bytes=len(source.payload), status=status,
            analyzer_version="document-extractors-1.0.0", metadata=metadata,
            extracted_text="\n\n".join(text for _, text in sections),
            text_sections=sections, tables=tables, references=references, warnings=warnings,
            limitations=("Declared document metadata is not authenticated.",))
        if persist and self.repository is not None:
            self._persist_result(result, actor=actor, context=context)
        return result

    def _context_is_current(self, context):
        return self.context_provider is None or self.context_provider() == context

    def _persist_result(self, analysis, *, actor, context):
        result_id = self.repository.record_analysis(analysis, actor=actor)
        self._audit("DOCUMENT_ANALYSIS_PERSISTED", actor, "SUCCESS", context,
            {"result_id": result_id, "attachment_id": analysis.attachment_id,
             "sha256": analysis.source_sha256, "format": analysis.detected_format.value,
             "status": analysis.status.value})
        return result_id

    def _audit(self, event, actor, outcome, context, details):
        if self.audit is not None and context.case_id and context.evidence_id:
            self.audit.record_event(event, actor, outcome, case_id=int(context.case_id),
                evidence_id=context.evidence_id, details=details)


def _validate_context(context, attachment_id, actor):
    if not isinstance(context, InvestigationContext):
        raise TypeError("A typed InvestigationContext is required.")
    if any(not getattr(context, field) for field in
           ("case_id", "evidence_id", "work_copy_id", "analysis_id")):
        raise ValueError("Case, evidence, working copy and analysis IDs are required.")
    if not attachment_id or not isinstance(attachment_id, str):
        raise ValueError("A stable attachment_id is required.")
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("A declared operator is required.")
    try:
        int(context.case_id)
    except (TypeError, ValueError) as error:
        raise ValueError("The case ID is invalid.") from error


def _validate_inventory_context(context):
    if not isinstance(context, InvestigationContext):
        raise TypeError("A typed InvestigationContext is required.")
    if any(not getattr(context, field) for field in
           ("case_id", "evidence_id", "work_copy_id", "analysis_id")):
        raise ValueError("Case, evidence, working copy and analysis IDs are required.")


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Document operation was cancelled.")


