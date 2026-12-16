"""Backward-compatible imports for pages not yet migrated to application APIs."""

from elowen.application.operation_coordinator import (
    ForensicTaskRunner,
    OperationCoordinator,
    TaskCancelled,
    TaskSubmission,
)
from PySide6.QtCore import QObject, Slot


class _OwnedResultRouter(QObject):
    def __init__(self, runner, owner_id, on_success, on_failure, on_finished, parent=None):
        super().__init__(parent)
        self.owner_id = owner_id
        self.on_success = on_success
        self.on_failure = on_failure
        self.on_finished = on_finished
        runner.completed.connect(self.consume)

    @Slot(object)
    def consume(self, result):
        if result.owner_id != self.owner_id:
            return
        key = result.key
        if result.state.value == "SUCCEEDED":
            if result.value is None:
                self.on_failure(key, "Operation completed without the required result payload.")
            else:
                self.on_success(key, result.value)
        else:
            error = result.error_message or result.error_code or result.state.value
            if result.error_type:
                error = f"{result.error_type}: {error}"
            diagnostic = [f"Operation ID: {result.operation_id}",
                f"Error code: {result.error_code or 'UNKNOWN'}",
                f"Exception type: {result.error_type or 'unknown'}"]
            if result.error_module:
                diagnostic.append(f"Module: {result.error_module}")
            if result.error_function:
                diagnostic.append(f"Function: {result.error_function}")
            if result.error_line is not None:
                diagnostic.append(f"Line: {result.error_line}")
            if result.error_details:
                diagnostic.append(result.error_details)
            if len(diagnostic) > 3:
                error = f"{error}\n" + "\n".join(diagnostic)
            if result.state.value == "CANCELLED":
                error = f"CANCELLED: {error}"
            self.on_failure(key, error)
        self.on_finished(key)


def connect_operation_results(runner, owner_id, on_success, on_failure, on_finished, parent=None):
    """Route typed terminal results only to their owning page.

    ``None`` is not silently discarded for an operation owned by the page; a
    missing payload is surfaced as a contract failure. Results from another
    page are ignored before their payload is inspected.
    """
    return _OwnedResultRouter(runner, owner_id, on_success, on_failure, on_finished, parent)

__all__ = ["ForensicTaskRunner", "OperationCoordinator", "TaskCancelled", "TaskSubmission",
    "connect_operation_results"]
