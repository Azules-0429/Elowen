from elowen.application.investigation_context import InvestigationContextStore
from elowen.domain.contracts import (InvestigationContext, OperationChannel, OperationRequest,
    OperationResult, OperationState)
from elowen.application.operation_coordinator import ForensicTaskRunner
from elowen.ui.task_runner import connect_operation_results


def test_investigation_context_invalidates_only_dependent_selection_ids():
    context = InvestigationContextStore()
    context.set(case_id="case-1", evidence_id="evidence-1", work_copy_id="copy-1",
                analysis_id="analysis-1", intelligence_run_id="run-1",
                conversation_id="conversation-1")

    changed = context.set(evidence_id="evidence-2")
    assert changed.case_id == "case-1"
    assert changed.evidence_id == "evidence-2"
    assert changed.work_copy_id is None
    assert changed.analysis_id is None
    assert changed.intelligence_run_id is None
    assert changed.conversation_id is None
    assert changed.revision == 2


def test_investigation_context_can_install_a_validated_selection_snapshot_atomically():
    context = InvestigationContextStore()
    changed = context.set(case_id="case-2", evidence_id="evidence-2", work_copy_id="copy-2",
                          analysis_id="analysis-2", intelligence_run_id="run-2")
    assert changed == InvestigationContext(case_id="case-2", evidence_id="evidence-2",
        work_copy_id="copy-2", analysis_id="analysis-2", intelligence_run_id="run-2",
        revision=1)


def test_investigation_context_clears_eie_only_when_its_scope_changes():
    context = InvestigationContextStore()
    context.set(case_id="case-1", evidence_id="evidence-1", work_copy_id="copy-2",
        analysis_id="analysis-2", intelligence_run_id="run-scope-a",
        conversation_id="conversation-a", period_start="2026-12-01")

    changed = context.set(conversation_id="conversation-b")
    assert changed.case_id == "case-1"
    assert changed.evidence_id == "evidence-1"
    assert changed.work_copy_id == "copy-2"
    assert changed.analysis_id == "analysis-2"
    assert changed.intelligence_run_id is None
    assert changed.conversation_id == "conversation-b"

    restored = context.set(intelligence_run_id="run-scope-b",
        conversation_id="conversation-b", period_start=None, period_end=None)
    assert restored.intelligence_run_id == "run-scope-b"
    assert restored.analysis_id == "analysis-2"
    assert restored.work_copy_id == "copy-2"


def test_typed_operation_contract_carries_context_and_channel():
    context = InvestigationContext(case_id="case-1", evidence_id="evidence-1", revision=3)
    request = OperationRequest("op-1", "image_preview", OperationChannel.MEDIA, context,
                               ("work_copy:copy-1",))
    assert request.context.evidence_id == "evidence-1"
    assert request.channel is OperationChannel.MEDIA
    assert request.resource_keys == ("work_copy:copy-1",)


def test_typed_result_router_discards_foreign_owner_and_surfaces_own_missing_payload():
    runner = ForensicTaskRunner()
    succeeded, failed, finished = [], [], []
    router = connect_operation_results(runner, "page:one", lambda key, value: succeeded.append((key, value)),
        lambda key, error: failed.append((key, error)), finished.append)
    context = InvestigationContext(case_id="synthetic-case", revision=4)
    runner.completed.emit(OperationResult("op-foreign", OperationState.SUCCEEDED, None,
        owner_id="page:other", operation_type="preview", key="preview", context=context))
    assert not succeeded and not failed and not finished
    runner.completed.emit(OperationResult("op-owned", OperationState.SUCCEEDED, {"ok": True},
        owner_id="page:one", operation_type="preview", key="preview", context=context))
    assert succeeded == [("preview", {"ok": True})]
    assert finished == ["preview"]
    runner.completed.emit(OperationResult("op-empty", OperationState.SUCCEEDED, None,
        owner_id="page:one", operation_type="preview", key="preview", context=context))
    assert failed == [("preview", "Operation completed without the required result payload.")]
    assert finished == ["preview", "preview"]
