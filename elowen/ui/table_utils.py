"""Helpers for result inventories whose cells are observations, not editors."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView


def make_table_item_read_only(item):
    """Remove the per-item edit flag while preserving selection and copy support."""
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def configure_read_only_table(table) -> None:
    """Disable view edit gestures and lock any cells already present."""
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            item = table.item(row, column)
            if item is not None:
                make_table_item_read_only(item)
