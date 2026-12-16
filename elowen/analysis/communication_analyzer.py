"""Explainable participant-conversation networks and local-time summaries."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import hashlib

import networkx as nx


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def build_communication_network(participants, conversations, messages):
    graph = nx.Graph()
    conversation_map = {item["id"]: item for item in conversations}
    conversation_stable = {item["id"]: (_stable_id("conversation", item.get("source_name") or item["title"])
                                        if item.get("source_name") else item["id"])
                           for item in conversations}
    participant_map = {item["id"]: item for item in participants}
    participant_stable = {item["id"]: (_stable_id("participant", "\0".join((
        conversation_map[item["conversation_id"]].get("source_name", conversation_map[item["conversation_id"]]["title"]),
        item["name"], item.get("phone") or ""))) if item.get("conversation_id") in conversation_map else item["id"])
        for item in participants}
    default_conversation = conversations[0] if len(conversations) == 1 else None
    for item in participants:
        participant_conversation = conversation_map.get(item.get("conversation_id"), default_conversation)
        graph.add_node(participant_stable[item["id"]], kind="participant", label=item["name"],
                       conversation_label=participant_conversation["title"] if participant_conversation else "",
                       observed=True)
    for item in conversations:
        graph.add_node(conversation_stable[item["id"]], kind="conversation", label=item["title"],
                       conversation_type=item["conversation_type"])
    edges = defaultdict(lambda: {"message_count": 0, "sent_count": 0, "received_count": 0,
                                 "first_local": None, "last_local": None})
    for message in messages:
        participant_id = message.get("participant_id")
        conversation_id = message["conversation_id"]
        if participant_id not in participant_map or conversation_id not in conversation_map:
            continue
        metrics = edges[(participant_stable[participant_id], conversation_stable[conversation_id])]
        metrics["message_count"] += 1
        if message["direction"] == "SENT":
            metrics["sent_count"] += 1
        elif message["direction"] == "RECEIVED":
            metrics["received_count"] += 1
        stamp = message.get("timestamp_local")
        if stamp:
            metrics["first_local"] = min(filter(None, (metrics["first_local"], stamp)), default=stamp)
            metrics["last_local"] = max(filter(None, (metrics["last_local"], stamp)), default=stamp)
    serialized_edges = []
    for (participant_id, conversation_id), metrics in sorted(edges.items(), key=lambda pair: (
            graph.nodes[pair[0][0]]["label"], graph.nodes[pair[0][1]]["label"], pair[0])):
        if not metrics["message_count"]:
            continue
        graph.add_edge(participant_id, conversation_id, **metrics)
        serialized_edges.append({"participant_id": participant_id, "conversation_id": conversation_id, **metrics})
    node_rows = []
    for node, attrs in sorted(graph.nodes(data=True), key=lambda pair: (
            pair[1]["kind"], pair[1]["label"], pair[1].get("conversation_label", ""), pair[0])):
        node_rows.append({"id": node, **attrs, "degree": int(graph.degree(node))})
    return {"model": "BIPARTITE_PARTICIPANT_CONVERSATION",
            "explanation": "An edge means that a participant label was observed in a conversation. It does not assert a direct exchange with every other group member.",
            "nodes": node_rows, "edges": serialized_edges,
            "participant_metrics": [{"participant_id": participant_stable[item["id"]], "label": item["name"],
                "message_count": sum(edge["message_count"] for edge in serialized_edges if edge["participant_id"] == participant_stable[item["id"]]),
                "conversation_count": int(graph.degree(participant_stable[item["id"]]))}
                for item in sorted(participants, key=lambda row: (row["name"], row.get("phone") or "", row["id"]))],
            "conversation_metrics": [{"conversation_id": conversation_stable[item["id"]], "label": item["title"],
                "conversation_type": item["conversation_type"], "observed_participant_count": int(graph.degree(conversation_stable[item["id"]]))}
                for item in sorted(conversations, key=lambda row: (row["title"], row.get("source_name", "")))]}


def summarize_timeline(messages, attachments=(), findings=(), *, participants=(), conversations=()):
    local_hours = Counter()
    local_days = Counter()
    weekdays = Counter()
    by_participant = Counter()
    by_type = Counter()
    utc_days = Counter()
    heatmap = Counter()
    valid_local = 0
    ambiguous = 0
    key_events = []
    participant_map = {item["id"]: item for item in participants}
    conversation_map = {item["id"]: item for item in conversations}
    for message in messages:
        person = participant_map.get(message.get("participant_id"))
        conversation = conversation_map.get(message.get("conversation_id"))
        participant_label = person["name"] if person else "SYSTEM_OR_UNKNOWN"
        conversation_label = conversation["title"] if conversation else "UNKNOWN_CONVERSATION"
        by_participant[f"{participant_label} · {conversation_label}"] += 1
        by_type[message["message_type"]] += 1
        local = message.get("timestamp_local")
        quality = message.get("timestamp_quality", "")
        if not local or "AMBIGUOUS" in quality or "INVALID" in quality:
            ambiguous += 1
        else:
            try:
                stamp = datetime.fromisoformat(local)
            except ValueError:
                ambiguous += 1
            else:
                valid_local += 1
                local_hours[f"{stamp.hour:02d}"] += 1
                local_days[stamp.date().isoformat()] += 1
                weekdays[WEEKDAYS[stamp.weekday()]] += 1
                heatmap[(WEEKDAYS[stamp.weekday()], stamp.hour)] += 1
        utc = message.get("timestamp_utc")
        if utc:
            try:
                utc_days[datetime.fromisoformat(utc).date().isoformat()] += 1
            except ValueError:
                pass
        if message.get("deleted_indicator"):
            key_events.append({"kind": "DELETION_INDICATOR", "message_id": message["id"],
                               **_event_provenance(message),
                               "timestamp_original": message.get("original_timestamp"),
                               "timestamp_local": message.get("timestamp_local"), "timestamp_utc": message.get("timestamp_utc")})
        if message.get("edited_indicator"):
            key_events.append({"kind": "EDIT_INDICATOR", "message_id": message["id"],
                               **_event_provenance(message),
                               "timestamp_original": message.get("original_timestamp"),
                               "timestamp_local": message.get("timestamp_local"), "timestamp_utc": message.get("timestamp_utc")})
        if message.get("call_indicator"):
            key_events.append({"kind": "CALL_INDICATOR", "message_id": message["id"],
                               **_event_provenance(message),
                               "timestamp_original": message.get("original_timestamp"),
                               "timestamp_local": message.get("timestamp_local"), "timestamp_utc": message.get("timestamp_utc")})
    message_map = {message["id"]: message for message in messages}
    for attachment in attachments:
        if attachment.get("message_id"):
            source = message_map.get(attachment["message_id"], {})
            key_events.append({"kind": "MULTIMEDIA_" + attachment["availability"],
                "message_id": attachment["message_id"], "attachment_id": attachment["id"],
                **_event_provenance(source),
                "timestamp_original": source.get("original_timestamp"),
                "timestamp_local": source.get("timestamp_local"), "timestamp_utc": source.get("timestamp_utc")})
    for finding in findings:
        for message_id in finding.get("message_ids", []):
            source = message_map.get(message_id, {})
            key_events.append({"kind": "FINDING_" + finding["rule_id"], "message_id": message_id,
                **_event_provenance(source),
                "timestamp_original": source.get("original_timestamp"),
                "timestamp_local": source.get("timestamp_local"), "timestamp_utc": source.get("timestamp_utc")})
    return {"time_bases": {"local": "Original/export local time when normalized; no zone implied.",
                           "utc": "Only explicitly configured and uniquely normalized source timestamps."},
            "local_hour": dict(sorted(local_hours.items())), "local_day": dict(sorted(local_days.items())),
            "weekday": {day: weekdays[day] for day in WEEKDAYS}, "utc_day": dict(sorted(utc_days.items())),
            "weekday_hour_heatmap": {f"{day}|{hour:02d}": count for (day, hour), count in sorted(heatmap.items())},
            "key_events": sorted(key_events, key=lambda item: (item.get("timestamp_local") or item.get("timestamp_utc") or "", item["kind"], item.get("line_start") or 0, item.get("message_id") or "")),
            "by_participant": dict(sorted(by_participant.items())), "by_message_type": dict(sorted(by_type.items())),
            "valid_local_timestamp_count": valid_local, "excluded_or_ambiguous_timestamp_count": ambiguous,
            "message_count": len(messages), "attachment_count": len(attachments), "related_finding_count": len(findings),
            "warning": "Local and UTC distributions are separate. Ambiguous or invalid times are excluded from temporal bins."}


def _stable_id(kind, value):
    return kind[0].upper() + hashlib.sha256((kind + "\0" + value).encode("utf-8")).hexdigest()[:24]


def _event_provenance(message):
    return {"source_name": message.get("source_name"),
            "line_start": message.get("line_start"), "line_end": message.get("line_end")}
