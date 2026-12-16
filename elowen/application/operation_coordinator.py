"""Structured Qt task controller with bounded, diagnosable operation state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
import traceback
from typing import Any, Callable
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from elowen.domain.contracts import (InvestigationContext, OperationAdmissionStatus,
    AnalysisValidationError, OperationAdmissionReason, OperationChannel, OperationFailure, OperationRequest,
    OperationResult, OperationState)


def _operation_failure(error: Exception, operation_id: str, code: str | None = None) -> OperationFailure:
    """Capture bounded stack locations only; never serialize source data or locals."""
    frames = traceback.extract_tb(error.__traceback__)[-12:]
    module = Path(frames[-1].filename).stem if frames else type(error).__module__
    function = frames[-1].name if frames else None
    line = frames[-1].lineno if frames else None
    trace = "\n".join(
        f"  at {Path(frame.filename).stem}.{frame.name} (line {frame.lineno})"
        for frame in frames
    )
    details = ("Sanitized traceback; source lines, local values and evidence content omitted.\n"
        + (trace or "  no Python traceback frame available"))[:4000]
    message = str(error).replace("\x00", "")[:1000] or type(error).__name__
    error_code = code or ("INPUT_VALIDATION" if isinstance(error, AnalysisValidationError)
        else "OPERATION_EXCEPTION")
    return OperationFailure(error_code, type(error).__name__, message, details,
        operation_id=operation_id, module=module, function=function, line=line)


class TaskCancelled(Exception):
    """Raised by a cooperative task when its cancellation event is set."""


@dataclass(frozen=True)
class TaskSubmission:
    status: OperationAdmissionStatus
    operation_id: str | None = None
    blocking_operation_id: str | None = None
    reason: str | None = None
    request_id: str | None = None
    owner_id: str = ""
    reason_code: OperationAdmissionReason | None = None

    def __post_init__(self):
        object.__setattr__(self, "status", OperationAdmissionStatus(self.status))

    @property
    def started(self) -> bool:
        return self.status == "STARTED"


@dataclass
class _Operation:
    operation_id: str
    owner_id: str
    key: str
    operation_type: str
    component: str
    channel: str
    resource_keys: tuple[str, ...]
    context: dict[str, str | None]
    idempotency_key: str | None
    state: str
    started_at_utc: str
    cancel_event: Event
    result: Any = None
    error: str | None = None
    error_code: str | None = None
    error_type: str | None = None
    error_details: str | None = None
    error_module: str | None = None
    error_function: str | None = None
    error_line: int | None = None
    reason_code: OperationAdmissionReason | None = None

    def public(self) -> dict[str, Any]:
        return {"operation_id": self.operation_id, "owner_id": self.owner_id,
            "operation_type": self.operation_type,
            "key": self.key, "component": self.component, "channel": self.channel,
            "resource_keys": self.resource_keys, "context": dict(self.context), "state": self.state,
            "started_at_utc": self.started_at_utc}


@dataclass
class _QueuedOperation:
    request_id: str
    owner_id: str
    key: str
    operation: Callable[..., Any]
    operation_type: str
    component: str
    channel: str
    context: dict[str, Any]
    idempotency_key: str | None
    cancel_aware: bool
    resource_keys: tuple[str, ...]
    precondition: Callable[[], bool] | None
    blocker_id: str | None


class _TaskSignals(QObject):
    succeeded = Signal(str, str, object)  # operation_id, key, result
    failed = Signal(str, str, object)     # operation_id, key, OperationFailure
    finished = Signal(str, str)           # operation_id, key


class _Task(QRunnable):
    def __init__(self, record: _Operation, operation: Callable[..., Any], *, cancel_aware=False):
        super().__init__()
        # QThreadPool's default auto-delete can destroy this task and its
        # signal QObject before queued GUI-thread deliveries have been handled.
        # The coordinator pins each runnable until its finished callback runs.
        self.setAutoDelete(False)
        self.record = record
        self.operation = operation
        self.cancel_aware = cancel_aware
        self.signals = _TaskSignals()

    @Slot()
    def run(self):
        try:
            if self.record.cancel_event.is_set():
                raise TaskCancelled("Operation was cancelled before it started.")
            result = self.operation(self.record.cancel_event) if self.cancel_aware else self.operation()
            self.signals.succeeded.emit(self.record.operation_id, self.record.key, result)
        except TaskCancelled as error:
            self.signals.failed.emit(self.record.operation_id, self.record.key,
                _operation_failure(error, self.record.operation_id, "CANCELLED"))
        except InterruptedError as error:
            if self.cancel_aware and self.record.cancel_event.is_set():
                self.signals.failed.emit(self.record.operation_id, self.record.key,
                    _operation_failure(error, self.record.operation_id, "CANCELLED"))
            else:
                self.signals.failed.emit(self.record.operation_id, self.record.key,
                    _operation_failure(error, self.record.operation_id))
        except Exception as error:
            self.signals.failed.emit(self.record.operation_id, self.record.key,
                _operation_failure(error, self.record.operation_id))
        finally:
            self.signals.finished.emit(self.record.operation_id, self.record.key)


class ForensicTaskRunner(QObject):
    """Track operation identity/lifecycle while keeping legacy keyed signals.

    The ``media_viewer`` channel serializes preview, audio decode and video decode.
    Other application operations retain the existing concurrent keyed behavior.
    ``active_tasks`` and ``start()`` remain available to existing pages.
    """

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    finished = Signal(str)
    transitioned = Signal(object)
    queued_started = Signal(str, str, str)  # request_id, key, operation_id
    queued_discarded = Signal(str, str, str)  # request_id, key, safe reason
    completed = Signal(object)  # typed OperationResult; emitted after resource release

    _CONTEXT_FIELDS = {"case_id", "evidence_id", "work_copy_id", "analysis_id",
        "intelligence_run_id", "attachment_id", "conversation_id", "context_revision",
        "period_start", "period_end"}

    def __init__(self, parent=None, pool=None, context_provider=None):
        super().__init__(parent)
        self.pool = pool or QThreadPool.globalInstance()
        self._context_provider = context_provider
        self._operations: dict[str, _Operation] = {}
        self._runnables: dict[str, _Task] = {}
        self._keys: dict[str, str] = {}
        self._queued: list[_QueuedOperation] = []
        self._queue_limit = 8
        self._transition_history: list[dict[str, Any]] = []
        self._history_limit = 256

    @property
    def active_tasks(self):
        """Compatibility view of active task keys used by existing UI pages."""
        return frozenset(self._keys)

    def set_context_provider(self, provider):
        """Attach the shared context source; operations retain a point-in-time snapshot."""
        self._context_provider = provider

    @property
    def active_operations(self):
        return tuple(record.public() for record in self._operations.values())

    @property
    def transition_history(self):
        """Bounded in-memory technical diagnostics; contains no evidence content."""
        return tuple(dict(item) for item in self._transition_history)

    def is_channel_busy(self, channel: str) -> bool:
        return any(record.channel == channel for record in self._operations.values())

    def is_resource_busy(self, resource_keys) -> bool:
        requested = frozenset(str(item) for item in resource_keys if item)
        return any(requested.intersection(record.resource_keys)
            for record in self._operations.values())

    def active_operation(self, channel: str | None = None) -> dict[str, Any] | None:
        record = next((item for item in self._operations.values()
            if channel is None or item.channel == channel), None)
        return record.public() if record else None

    def request_for(self, operation_id: str) -> OperationRequest | None:
        record = self._operations.get(operation_id)
        if record is None:
            return None
        raw = record.context
        context = InvestigationContext(
            case_id=raw.get("case_id"), evidence_id=raw.get("evidence_id"),
            work_copy_id=raw.get("work_copy_id"), analysis_id=raw.get("analysis_id"),
            intelligence_run_id=raw.get("intelligence_run_id"),
            conversation_id=raw.get("conversation_id"), period_start=raw.get("period_start"),
            period_end=raw.get("period_end"), revision=int(raw.get("context_revision", 0)))
        try:
            channel = OperationChannel(record.channel)
        except ValueError:
            channel = OperationChannel.UI
        return OperationRequest(record.operation_id, record.operation_type, channel,
            context, record.resource_keys, record.owner_id)

    def submit(self, key: str, operation: Callable[..., Any], *, operation_type: str | None = None,
               component: str = "unspecified", channel: str = "default",
               owner_id: str | None = None,
               context: dict[str, Any] | None = None, idempotency_key: str | None = None,
               cancel_aware: bool = False, resource_keys=(), queue_if_busy: bool = False,
               precondition: Callable[[], bool] | None = None) -> TaskSubmission:
        resource_keys = tuple(str(item) for item in resource_keys if item)
        owner_id = owner_id or (component if component != "unspecified" else key)
        requested_resources = frozenset(resource_keys)
        existing_id = self._keys.get(key)
        if existing_id:
            existing = self._operations[existing_id]
            if idempotency_key and existing.idempotency_key == idempotency_key:
                self._record_transition(existing, "RUNNING", reason="IDEMPOTENT_DUPLICATE_ATTACHED")
                return TaskSubmission("ALREADY_RUNNING", existing.operation_id,
                    reason="Equivalent operation is already running.", owner_id=owner_id,
                    reason_code=OperationAdmissionReason.IDEMPOTENT_DUPLICATE_ATTACHED)
            if channel == existing.channel == "media_viewer":
                if queue_if_busy:
                    return self._queue_request(key, operation, operation_type, component, channel,
                        owner_id, context, idempotency_key, cancel_aware, resource_keys, precondition, existing)
                self._record_rejection(key=key, operation_type=operation_type or key,
                    component=component, channel=channel, context=context,
                    reason=OperationAdmissionReason.CHANNEL_BUSY_DIFFERENT_REQUEST,
                    blocking=existing, owner_id=owner_id)
                return TaskSubmission("BUSY", blocking_operation_id=existing.operation_id,
                    reason=f"Different {existing.operation_type} request is active in {channel}.",
                    owner_id=owner_id, reason_code=OperationAdmissionReason.CHANNEL_BUSY_DIFFERENT_REQUEST)
            self._record_transition(existing, existing.state, reason="DUPLICATE_KEY_REJECTED",
                requested_component=component, requested_type=operation_type or key)
            return TaskSubmission("REJECTED", existing.operation_id,
                reason="An operation with this task key is already active.", owner_id=owner_id,
                reason_code=OperationAdmissionReason.DUPLICATE_KEY_REJECTED)

        if channel == "media_viewer":
            blocker = next((record for record in self._operations.values()
                if record.channel == channel), None)
            if blocker:
                if queue_if_busy:
                    return self._queue_request(key, operation, operation_type, component, channel,
                        owner_id, context, idempotency_key, cancel_aware, resource_keys, precondition, blocker)
                self._record_rejection(key=key, operation_type=operation_type or key,
                    component=component, channel=channel, context=context,
                    reason=OperationAdmissionReason.CHANNEL_BUSY_DIFFERENT_REQUEST,
                    blocking=blocker, owner_id=owner_id)
                return TaskSubmission("BUSY", blocking_operation_id=blocker.operation_id,
                    reason=f"{blocker.operation_type} is active in {channel}.", owner_id=owner_id,
                    reason_code=OperationAdmissionReason.CHANNEL_BUSY_DIFFERENT_REQUEST)

        if requested_resources:
            blocker = next((record for record in self._operations.values()
                if requested_resources.intersection(record.resource_keys)), None)
            if blocker:
                if queue_if_busy:
                    return self._queue_request(key, operation, operation_type, component, channel,
                        owner_id, context, idempotency_key, cancel_aware, resource_keys, precondition, blocker)
                self._record_rejection(key=key, operation_type=operation_type or key,
                    component=component, channel=channel, context=context,
                    reason=OperationAdmissionReason.RESOURCE_BUSY, blocking=blocker,
                    requested_resources=tuple(sorted(requested_resources)), owner_id=owner_id)
                return TaskSubmission("BUSY", blocking_operation_id=blocker.operation_id,
                    reason="A task using the same forensic resource is still active.", owner_id=owner_id,
                    reason_code=OperationAdmissionReason.RESOURCE_BUSY)

        if component == "unspecified":
            if key.startswith(("import", "verify", "work_copy", "copy_check")):
                component = "EvidencePage/IntegrityPage"
            elif key.startswith(("analysis", "intelligence", "preview", "audio", "video", "vcard", "finding")):
                component = "AnalysisPage/IntelligencePage"
            elif key.startswith("audit"):
                component = "AuditPage"
            elif key.startswith("report"):
                component = "ReportsPage"
            else:
                component = "ApplicationTask"
        supplied_context = {}
        if self._context_provider is not None:
            try:
                shared = self._context_provider()
                supplied_context.update(shared.as_dict() if hasattr(shared, "as_dict") else dict(shared or {}))
            except Exception:
                # A context provider is diagnostic metadata and must not prevent
                # the caller from submitting an operation with explicit context.
                supplied_context = {}
        explicit = context or {}
        for parent, descendants in (
            ("case_id", ("evidence_id", "work_copy_id", "analysis_id", "intelligence_run_id", "conversation_id")),
            ("evidence_id", ("work_copy_id", "analysis_id", "intelligence_run_id", "conversation_id")),
            ("work_copy_id", ("analysis_id", "intelligence_run_id", "conversation_id")),
            ("analysis_id", ("intelligence_run_id", "conversation_id")),
            ("intelligence_run_id", ("conversation_id",)),
        ):
            if parent in explicit and str(explicit.get(parent) or "") != str(supplied_context.get(parent) or ""):
                for field in descendants:
                    if field not in explicit:
                        supplied_context[field] = None
        supplied_context.update(explicit)
        safe_context = {str(name): (str(value) if value is not None else None)
            for name, value in supplied_context.items()
            if name in self._CONTEXT_FIELDS and (value is not None or name in explicit)}
        now = datetime.now(timezone.utc).isoformat()
        record = _Operation(operation_id=uuid4().hex, key=key,
            owner_id=owner_id,
            operation_type=operation_type or key, component=component, channel=channel,
            resource_keys=tuple(sorted(requested_resources)),
            context=safe_context, idempotency_key=idempotency_key, state="IDLE",
            started_at_utc=now, cancel_event=Event())
        self._operations[record.operation_id] = record
        self._keys[key] = record.operation_id
        self._record_transition(record, "CREATED")
        self._record_transition(record, "VALIDATING")
        self._record_transition(record, "RUNNING")
        task = _Task(record, operation, cancel_aware=cancel_aware)
        self._runnables[record.operation_id] = task
        task.signals.succeeded.connect(self._on_succeeded)
        task.signals.failed.connect(self._on_failed)
        task.signals.finished.connect(self._on_finished)
        try:
            self.pool.start(task)
        except Exception as error:
            failure = _operation_failure(error, record.operation_id,
                OperationAdmissionReason.WORKER_START_FAILED.value)
            record.error = failure.message
            record.error_code = failure.error_code
            record.error_type = failure.error_type
            record.error_details = failure.details
            record.error_module = failure.module
            record.error_function = failure.function
            record.error_line = failure.line
            record.reason_code = OperationAdmissionReason.WORKER_START_FAILED
            self._record_transition(record, "FAILED", reason=OperationAdmissionReason.WORKER_START_FAILED)
            self._remove_active(record)
            self._record_release(record, reason="WORKER_START_FAILED")
            self._runnables.pop(record.operation_id, None)
            task.signals.deleteLater()
            self.completed.emit(self._terminal_result(record))
            self.failed.emit(key, f"{record.error_type}: {record.error}")
            self.finished.emit(key)
            return TaskSubmission("FAILED", record.operation_id, reason=record.error,
                owner_id=owner_id, reason_code=OperationAdmissionReason.WORKER_START_FAILED)
        return TaskSubmission("STARTED", record.operation_id, owner_id=owner_id)

    def start(self, key, operation, **metadata):
        """Legacy bool API; detailed callers should use ``submit``."""
        return self.submit(key, operation, **metadata).started

    def request_cancel(self, operation_id: str) -> bool:
        record = self._operations.get(operation_id)
        if not record:
            return False
        record.cancel_event.set()
        self._record_transition(record, "CANCELLING", reason="CANCELLATION_REQUESTED")
        return True

    def cancel_queued(self, request_id: str, reason: str = "CONTEXT_CHANGED") -> bool:
        for index, request in enumerate(self._queued):
            if request.request_id == request_id:
                self._queued.pop(index)
                self._record_queue_event(request, "DISCARDED", reason=reason)
                self.queued_discarded.emit(request.request_id, request.key, reason)
                return True
        return False

    def _queue_request(self, key, operation, operation_type, component, channel, owner_id,
                       context, idempotency_key, cancel_aware, resource_keys,
                       precondition, blocker):
        for pending in self._queued:
            if idempotency_key and pending.idempotency_key == idempotency_key:
                return TaskSubmission("QUEUED", blocking_operation_id=pending.blocker_id,
                    reason="Equivalent request is already queued.", request_id=pending.request_id,
                    owner_id=owner_id)
        if len(self._queued) >= self._queue_limit:
            self._record_rejection(key=key, operation_type=operation_type or key,
                component=component, channel=channel, context=context,
                reason=OperationAdmissionReason.OPERATION_QUEUE_FULL, blocking=blocker,
                owner_id=owner_id)
            return TaskSubmission("REJECTED", blocking_operation_id=blocker.operation_id,
                reason="The bounded operation queue is full.", owner_id=owner_id,
                reason_code=OperationAdmissionReason.OPERATION_QUEUE_FULL)
        shared = {}
        if self._context_provider is not None:
            try:
                snapshot = self._context_provider()
                shared = snapshot.as_dict() if hasattr(snapshot, "as_dict") else dict(snapshot or {})
            except Exception:
                shared = {}
        shared.update(context or {})
        request = _QueuedOperation(request_id=uuid4().hex, owner_id=owner_id, key=key, operation=operation,
            operation_type=operation_type or key, component=component, channel=channel,
            context={name: (str(value) if value is not None else None) for name, value in shared.items()
                     if name in self._CONTEXT_FIELDS and (value is not None or name in (context or {}))},
            idempotency_key=idempotency_key, cancel_aware=cancel_aware,
            resource_keys=tuple(str(item) for item in resource_keys if item),
            precondition=precondition, blocker_id=blocker.operation_id)
        self._queued.append(request)
        self._record_queue_event(request, "QUEUED", reason="RESOURCE_OR_CHANNEL_BUSY")
        return TaskSubmission("QUEUED", blocking_operation_id=blocker.operation_id,
            reason="Request queued until its resources are available.", request_id=request.request_id,
            owner_id=owner_id)

    def _record_queue_event(self, request, state, *, reason):
        event = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": None, "request_id": request.request_id,
            "operation_type": request.operation_type, "key": request.key,
            "owner_id": request.owner_id, "component": request.component, "channel": request.channel,
            "context": {name: str(value) for name, value in request.context.items()
                        if name in self._CONTEXT_FIELDS and value is not None},
            "previous_state": "QUEUED" if state == "DISCARDED" else "PENDING",
            "state": state, "reason": reason,
            "blocking_operation_id": request.blocker_id,
            "active_operation_ids": tuple(self._operations)}
        self._append_history(event)

    def _drain_queue(self):
        index = 0
        while index < len(self._queued):
            request = self._queued[index]
            if request.key in self._keys:
                index += 1
                continue
            blocker = next((record for record in self._operations.values()
                if (request.channel == "media_viewer" and record.channel == request.channel)
                or set(request.resource_keys).intersection(record.resource_keys)), None)
            if blocker:
                request.blocker_id = blocker.operation_id
                index += 1
                continue
            self._queued.pop(index)
            try:
                valid = request.precondition is None or bool(request.precondition())
            except Exception:
                valid = False
            if not valid:
                self._record_queue_event(request, "DISCARDED", reason="PRECONDITION_FAILED")
                self.queued_discarded.emit(request.request_id, request.key, "PRECONDITION_FAILED")
                continue
            result = self.submit(request.key, request.operation,
                operation_type=request.operation_type, component=request.component,
                owner_id=request.owner_id,
                channel=request.channel, context=request.context,
                idempotency_key=request.idempotency_key, cancel_aware=request.cancel_aware,
                resource_keys=request.resource_keys)
            if result.started:
                self.queued_started.emit(request.request_id, request.key, result.operation_id or "")
            elif result.status == "ALREADY_RUNNING":
                self.queued_started.emit(request.request_id, request.key, result.operation_id or "")
            else:
                self._record_queue_event(request, "DISCARDED", reason="START_REJECTED")
                self.queued_discarded.emit(request.request_id, request.key, "START_REJECTED")

    def record_event(self, event_type: str, *, component: str, context=None,
                     reason: str | None = None, request_id: str | None = None,
                     blocking_operation_id: str | None = None, owner_id: str | None = None):
        active = self._operations.get(blocking_operation_id) if blocking_operation_id else None
        event = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": None, "request_id": request_id, "operation_type": event_type,
            "owner_id": owner_id or component, "key": None, "component": component, "channel": "navigation",
            "context": {str(name): str(value) for name, value in (context or {}).items()
                if name in self._CONTEXT_FIELDS and value is not None},
            "previous_state": "PENDING", "state": event_type,
            "blocking_operation_id": blocking_operation_id,
            "reason": reason, "blocking_operation": active.public() if active else None,
            "active_operation_ids": tuple(self._operations)}
        self._append_history(event)

    def _record_transition(self, record: _Operation, state: str, **details):
        previous = record.state
        record.state = state
        event = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": record.operation_id, "operation_type": record.operation_type,
            "owner_id": record.owner_id, "request_id": None, "key": record.key,
            "component": record.component, "channel": record.channel,
            "context": dict(record.context), "previous_state": previous, "state": state,
            "reason": None, "blocking_operation_id": None, "blocking_operation": None,
            "requested_resource_keys": (),
            "active_operation_ids": tuple(self._operations)}
        event.update(details)
        self._append_history(event)

    def _record_rejection(self, *, key, operation_type, component, channel, context,
                          reason, blocking, requested_resources=(), owner_id=None):
        event = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": None, "operation_type": operation_type, "key": key,
            "owner_id": owner_id or component, "request_id": None,
            "component": component, "channel": channel, "context": {
                str(name): str(value) for name, value in (context or {}).items()
                if name in self._CONTEXT_FIELDS and value is not None},
            "previous_state": "IDLE", "state": "REJECTED", "reason": reason,
            "blocking_operation_id": blocking.operation_id,
            "requested_resource_keys": tuple(requested_resources),
            "blocking_operation": blocking.public(),
            "active_operation_ids": tuple(self._operations)}
        self._append_history(event)

    def _remove_active(self, record: _Operation):
        self._operations.pop(record.operation_id, None)
        if self._keys.get(record.key) == record.operation_id:
            self._keys.pop(record.key, None)

    def _record_release(self, record: _Operation, *, reason):
        event = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": record.operation_id, "operation_type": record.operation_type,
            "owner_id": record.owner_id, "request_id": None, "key": record.key,
            "component": record.component, "channel": record.channel,
            "resource_keys": record.resource_keys, "context": dict(record.context),
            "previous_state": record.state, "state": "RELEASED", "reason": reason,
            "blocking_operation_id": None, "blocking_operation": None,
            "requested_resource_keys": (), "active_operation_ids": tuple(self._operations)}
        self._append_history(event)

    @staticmethod
    def _context_snapshot(raw):
        try:
            revision = int(raw.get("context_revision", 0))
        except (TypeError, ValueError):
            revision = 0
        return InvestigationContext(case_id=raw.get("case_id"), evidence_id=raw.get("evidence_id"),
            work_copy_id=raw.get("work_copy_id"), analysis_id=raw.get("analysis_id"),
            intelligence_run_id=raw.get("intelligence_run_id"),
            conversation_id=raw.get("conversation_id"), period_start=raw.get("period_start"),
            period_end=raw.get("period_end"), revision=revision)

    def _terminal_result(self, record):
        error_code = (record.error_code or (record.reason_code.value if record.reason_code else None))
        return OperationResult(record.operation_id, OperationState(record.state),
            value=record.result, error_code=error_code, owner_id=record.owner_id,
            operation_type=record.operation_type, key=record.key,
            context=self._context_snapshot(record.context), error_message=record.error,
            reason_code=record.reason_code, error_type=record.error_type,
            error_details=record.error_details, error_module=record.error_module,
            error_function=record.error_function, error_line=record.error_line)

    def _append_history(self, event):
        """Store transitions with one stable set of optional fields."""
        normalized = {"occurred_at_utc": datetime.now(timezone.utc).isoformat(),
            "operation_id": None, "request_id": None, "operation_type": None,
            "owner_id": None, "key": None, "component": None, "channel": None,
            "context": {}, "previous_state": None, "state": None, "reason": None,
            "blocking_operation_id": None, "blocking_operation": None,
            "requested_resource_keys": (), "active_operation_ids": tuple(self._operations)}
        normalized.update(event)
        self._transition_history.append(normalized)
        del self._transition_history[:-self._history_limit]
        self.transitioned.emit(dict(normalized))

    @Slot(str, str, object)
    def _on_succeeded(self, operation_id, key, result):
        record = self._operations.get(operation_id)
        if record:
            record.result = result
            self._record_transition(record, "SUCCEEDED")
        self.succeeded.emit(key, result)

    @Slot(str, str, object)
    def _on_failed(self, operation_id, key, failure):
        if not isinstance(failure, OperationFailure):
            failure = OperationFailure("OPERATION_EXCEPTION", None, str(failure),
                operation_id=operation_id)
        record = self._operations.get(operation_id)
        if record:
            record.error = failure.message
            record.error_code = failure.error_code
            record.error_type = failure.error_type
            record.error_details = failure.details
            record.error_module = failure.module
            record.error_function = failure.function
            record.error_line = failure.line
            if failure.error_code == "CANCELLED":
                record.reason_code = OperationAdmissionReason.CANCELLED
                self._record_transition(record, "CANCELLED", reason="COOPERATIVE_CANCELLATION")
            else:
                record.reason_code = OperationAdmissionReason.OPERATION_EXCEPTION
                self._record_transition(record, "FAILED", reason="OPERATION_EXCEPTION",
                    error_type=failure.error_type)
        legacy_error = (f"{failure.error_type}: {failure.message}" if failure.error_type
            else failure.message)
        if failure.error_code == "CANCELLED":
            legacy_error = f"CANCELLED: {legacy_error}"
        self.failed.emit(key, legacy_error)

    @Slot(str, str)
    def _on_finished(self, operation_id, key):
        record = self._operations.get(operation_id)
        if record:
            if record.state not in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                record.reason_code = OperationAdmissionReason.WORKER_FINISHED_WITHOUT_RESULT
                self._record_transition(record, "FAILED", reason="WORKER_FINISHED_WITHOUT_RESULT")
            self._remove_active(record)
            self._record_release(record, reason="WORKER_FINISHED")
            terminal = self._terminal_result(record)
        else:
            terminal = None
        self.finished.emit(key)
        self._drain_queue()
        if terminal is not None:
            self.completed.emit(terminal)
        runnable = self._runnables.pop(operation_id, None)
        if runnable is not None:
            runnable.signals.deleteLater()


class OperationCoordinator(ForensicTaskRunner):
    """Application-facing coordinator; legacy pages can keep the old type name."""

    CHANNELS = frozenset(channel.value for channel in OperationChannel)
