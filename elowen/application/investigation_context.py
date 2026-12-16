"""Shared, immutable investigation selection with dependent-ID invalidation."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from elowen.domain.contracts import InvestigationContext


class InvestigationContextStore(QObject):
    changed = Signal(object, object)  # previous, current immutable snapshots

    _FIELDS = frozenset(InvestigationContext.__dataclass_fields__) - {"revision"}

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._current = InvestigationContext()

    @property
    def current(self) -> InvestigationContext:
        return self._current

    def set(self, **changes: Any) -> InvestigationContext:
        unknown = set(changes) - self._FIELDS
        if unknown:
            raise TypeError(f"Unknown investigation context fields: {', '.join(sorted(unknown))}")
        normalized = {name: (None if value in (None, "") else str(value))
                      for name, value in changes.items()}
        previous = self._current
        values = previous.as_dict()
        values.pop("context_revision", None)
        values.update(normalized)

        if values["case_id"] != previous.case_id:
            for field in ("evidence_id", "work_copy_id", "analysis_id",
                          "intelligence_run_id", "conversation_id", "period_start", "period_end"):
                if field not in normalized:
                    values[field] = None
        elif values["evidence_id"] != previous.evidence_id:
            for field in ("work_copy_id", "analysis_id", "intelligence_run_id", "conversation_id",
                          "period_start", "period_end"):
                if field not in normalized:
                    values[field] = None
        elif values["work_copy_id"] != previous.work_copy_id:
            for field in ("analysis_id", "intelligence_run_id", "conversation_id", "period_start", "period_end"):
                if field not in normalized:
                    values[field] = None
        elif values["analysis_id"] != previous.analysis_id:
            for field in ("intelligence_run_id", "conversation_id", "period_start", "period_end"):
                if field not in normalized:
                    values[field] = None
        elif values["intelligence_run_id"] != previous.intelligence_run_id:
            for field in ("conversation_id", "period_start", "period_end"):
                if field not in normalized:
                    values[field] = None
        elif any(values[field] != getattr(previous, field)
                 for field in ("conversation_id", "period_start", "period_end")):
            if "intelligence_run_id" not in normalized:
                values["intelligence_run_id"] = None

        fields = tuple(self._FIELDS)
        if all(getattr(previous, field) == values[field] for field in fields):
            return previous
        self._current = InvestigationContext(**{
            field: values[field] for field in self._FIELDS
        }, revision=previous.revision + 1)
        self.changed.emit(previous, self._current)
        return self._current

    def clear(self) -> InvestigationContext:
        return self.set(**{field: None for field in self._FIELDS})

