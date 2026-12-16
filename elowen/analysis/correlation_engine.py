"""Exact, case-scoped correlations with explicit provenance."""

from __future__ import annotations


CORRELATABLE_TYPES = {"EMAIL_TEXT", "PHONE_TEXT", "IPV4", "IPV6", "URL_TEXT", "COORDINATE_TEXT"}


def correlate_with_existing(artifacts, existing_artifacts):
    old = {}
    for item in existing_artifacts:
        key = (item["artifact_type"], item["value_normalized"])
        if key[0] in CORRELATABLE_TYPES and key[1]:
            old.setdefault(key, []).append(item)
    matches = []
    grouped = {}
    for item in artifacts:
        key = (item["artifact_type"], item["value_normalized"])
        if key not in old or not key[1]:
            continue
        combined = grouped.setdefault(key, {"artifact_type": key[0], "value_normalized": key[1],
            "message_id": item.get("message_id"), "evidence_ids": set(), "prior_artifact_ids": set()})
        combined["evidence_ids"].add(item["evidence_id"])
        combined["evidence_ids"].update(row["evidence_id"] for row in old[key])
        combined["prior_artifact_ids"].update(row["id"] for row in old[key])
    for item in grouped.values():
        if len(item["evidence_ids"]) > 1:
            item["evidence_ids"] = sorted(item["evidence_ids"])
            item["prior_artifact_ids"] = sorted(item["prior_artifact_ids"])
            matches.append(item)
    return matches
