import csv
import json

from elowen.core.audit_manager import AuditManager


def test_json_export_records_action_and_contains_chain(tmp_path):
    manager = AuditManager(tmp_path / "audit.db")
    manager.record_event(
        "AUDIT_BASELINE", "Synthetic operator", details={"test": True}
    )
    destination = tmp_path / "exports" / "audit.json"

    manager.export_events(destination, "json", "Declared exporter")

    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert len(payload["events"]) == 1
    assert manager.list_events()[0]["event_type"] == "AUDIT_EXPORTED"
    assert manager.verify_chain()["valid"] is True


def test_csv_export_contains_hash_fields(tmp_path):
    manager = AuditManager(tmp_path / "audit.db")
    manager.record_event("AUDIT_BASELINE", "Synthetic operator")
    destination = tmp_path / "audit.csv"

    manager.export_events(destination, "csv", "Declared exporter")

    with destination.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    assert rows[0]["previous_hash"]
    assert rows[0]["event_hash"]


def test_checkpoint_exports_chain_head_and_disclaimer(tmp_path):
    manager = AuditManager(tmp_path / "audit.db")
    destination = tmp_path / "checkpoint.json"

    checkpoint = manager.export_checkpoint(destination, "Declared exporter")

    stored = json.loads(destination.read_text(encoding="utf-8"))
    assert stored == checkpoint
    assert checkpoint["event_count"] == 0
    assert checkpoint["head_hash"] != manager.verify_chain()["head_hash"]
    assert "not a digital signature" in checkpoint["note"]
