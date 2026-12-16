"""Context-bound, local geospatial review over completed and verified analyses."""

from __future__ import annotations

from datetime import date, datetime, timezone

from elowen.analysis.geospatial_engine import extract_geospatial_observations
from elowen.domain.contracts import InvestigationContext
from elowen.domain.geospatial import GeospatialResult
from elowen.infrastructure.repositories.geospatial_repository import GeospatialRepository


class GeospatialService:
    def __init__(self, db_path, *, provenance_verifier, context_provider=None, audit=None):
        self.repository = GeospatialRepository(db_path)
        self.provenance_verifier = provenance_verifier
        self.context_provider = context_provider
        self.audit = audit

    def inspect_run(self, context: InvestigationContext, *, actor: str,
                    cancel_event=None) -> GeospatialResult:
        _validate_request(context, actor)
        audit_context = {"analysis_id": context.analysis_id,
            "work_copy_id": context.work_copy_id,
            "intelligence_run_id": context.intelligence_run_id,
            "conversation_id": context.conversation_id,
            "period_start": context.period_start, "period_end": context.period_end}
        self._audit("GEOSPATIAL_ANALYSIS_REQUESTED", actor, "SUCCESS", context, audit_context)
        try:
            _check_cancel(cancel_event)
            self._require_current(context)
            before = self.provenance_verifier(context.analysis_id, actor=actor)
            if not before.get("verified"):
                raise ValueError("Analysis provenance did not verify before geospatial review.")
            _check_cancel(cancel_event)
            inputs = self.repository.load_run_inputs(context, cancel_event=cancel_event)
            if not self._is_current(context):
                raise ValueError("Investigation context changed while loading geospatial sources.")
            observations, engine_limits = extract_geospatial_observations(
                case_id=context.case_id, evidence_id=context.evidence_id,
                work_copy_id=context.work_copy_id, analysis_id=context.analysis_id,
                intelligence_run_id=context.intelligence_run_id,
                messages=inputs["messages"], artifacts=inputs["artifacts"], media=inputs["media"],
                cancel_event=cancel_event, conversation_id=context.conversation_id,
                period_start=context.period_start, period_end=context.period_end)
            _check_cancel(cancel_event)
            after = self.provenance_verifier(context.analysis_id, actor=actor)
            if not after.get("verified"):
                raise ValueError("Analysis provenance changed or failed after geospatial review.")
            if not self._is_current(context):
                raise ValueError("Investigation context changed before geospatial results were published.")
            limits = tuple(dict.fromkeys((*inputs["limits"], *engine_limits)))
            result = GeospatialResult(case_id=str(context.case_id),
                evidence_id=context.evidence_id, work_copy_id=context.work_copy_id,
                analysis_id=context.analysis_id, intelligence_run_id=context.intelligence_run_id,
                observations=observations, source_sha256=inputs["source_sha256"],
                intelligence_result_sha256=inputs["result_sha256"],
                generated_at_utc=datetime.now(timezone.utc).isoformat(),
                conversation_id=context.conversation_id,
                period_start=context.period_start, period_end=context.period_end,
                limits_applied=limits,
                warnings=("EXIF and message content are declarations; location and physical presence are not authenticated.",))
            self._audit("GEOSPATIAL_ANALYSIS_COMPLETED", actor, "SUCCESS", context,
                {**audit_context, "source_sha256": result.source_sha256,
                 "intelligence_result_sha256": result.intelligence_result_sha256,
                 "observation_count": len(observations), "limits": list(limits)})
            return result
        except InterruptedError:
            self._audit("GEOSPATIAL_ANALYSIS_CANCELLED", actor, "WARNING", context, audit_context)
            raise
        except (ValueError, TypeError) as error:
            self._audit("GEOSPATIAL_ANALYSIS_FAILED", actor, "WARNING", context,
                {**audit_context, "reason_code": type(error).__name__})
            raise
        except Exception as error:
            self._audit("GEOSPATIAL_ANALYSIS_FAILED", actor, "FAILURE", context,
                {**audit_context, "error_type": type(error).__name__})
            raise

    def submit_inspection(self, coordinator, context: InvestigationContext, *, actor: str, owner_id: str):
        _validate_request(context, actor)
        if not isinstance(owner_id, str) or not owner_id:
            raise ValueError("A stable geospatial operation owner is required.")
        key = (f"geospatial:{context.case_id}:{context.evidence_id}:{context.work_copy_id}:"
               f"{context.analysis_id}:{context.intelligence_run_id}")
        return coordinator.submit(key, lambda cancel: self.inspect_run(
                context, actor=actor, cancel_event=cancel),
            operation_type="GEOSPATIAL_REVIEW", component="GeospatialService",
            channel="analysis", owner_id=owner_id, context=context.as_dict(),
            idempotency_key=key, cancel_aware=True,
            resource_keys=(f"geospatial:{context.case_id}:{context.intelligence_run_id}",),
            precondition=lambda: self._is_current(context))

    @staticmethod
    def result_matches_context(result, *, context, owner_id):
        return (result is not None and result.owner_id == owner_id
            and result.operation_type == "GEOSPATIAL_REVIEW"
            and result.context == context
            and result.state.value == "SUCCEEDED"
            and isinstance(result.value, GeospatialResult)
            and (result.value.case_id, result.value.evidence_id, result.value.work_copy_id,
                 result.value.analysis_id, result.value.intelligence_run_id) ==
                (str(context.case_id), context.evidence_id, context.work_copy_id,
                 context.analysis_id, context.intelligence_run_id)
            and (result.value.conversation_id, result.value.period_start, result.value.period_end) ==
                (context.conversation_id, context.period_start, context.period_end))

    def _is_current(self, context):
        return self.context_provider is None or self.context_provider() == context

    def _require_current(self, context):
        if not self._is_current(context):
            raise ValueError("Investigation context is no longer current.")

    def _audit(self, event, actor, outcome, context, details):
        if self.audit is not None:
            self.audit.record_event(event, actor, outcome, case_id=int(context.case_id),
                                    evidence_id=context.evidence_id, details=details)


def _validate_request(context, actor):
    if not isinstance(context, InvestigationContext):
        raise TypeError("Geospatial review requires a typed InvestigationContext.")
    if any(not getattr(context, field) for field in
           ("case_id", "evidence_id", "work_copy_id", "analysis_id", "intelligence_run_id")):
        raise ValueError("Select a complete case, evidence, working copy, analysis and EIE run first.")
    try:
        int(context.case_id)
    except (TypeError, ValueError) as error:
        raise ValueError("Case ID is invalid.") from error
    try:
        start = date.fromisoformat(context.period_start) if context.period_start else None
        end = date.fromisoformat(context.period_end) if context.period_end else None
    except (TypeError, ValueError) as error:
        raise ValueError("Geospatial date scope must use ISO local dates.") from error
    if start and end and start > end:
        raise ValueError("Geospatial local date scope is reversed.")
    if not isinstance(actor, str) or not actor.strip():
        raise ValueError("A declared operator is required.")


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Geospatial operation was cancelled.")
