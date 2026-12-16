"""Deterministic, offline interpretation of already-extracted location sources."""

from __future__ import annotations

import hashlib
import json
import math
import re
from urllib.parse import parse_qs, unquote, urlsplit

from elowen.domain.geospatial import GeospatialObservation


MAX_OBSERVATIONS = 10_000
MAX_MESSAGE_CHARS = 1024 * 1024
MAX_TOTAL_MESSAGE_BYTES = 64 * 1024 * 1024
MAX_URL_CHARS = 2_048
_PAIR = re.compile(r"(?<![\w.])([+-]?\d{1,2}(?:\.\d{1,10})?)\s*[,; ]\s*([+-]?\d{1,3}(?:\.\d{1,10})?)(?![\w.])")
_GEO_URI = re.compile(r"(?i)(?<![\w])geo:([-+]?\d{1,2}(?:\.\d{1,10})?),\s*([-+]?\d{1,3}(?:\.\d{1,10})?)")
_MAP_HOSTS = {"google.com", "www.google.com", "maps.google.com", "maps.app.goo.gl"}
_LIMITATION = ("METADATA_UNAUTHENTICATED", "NO_PHYSICAL_PRESENCE_INFERENCE",
               "MAP_LINKS_NEVER_OPENED")


def extract_geospatial_observations(*, case_id, evidence_id, work_copy_id,
        analysis_id, intelligence_run_id, messages, artifacts, media,
        max_observations=MAX_OBSERVATIONS, cancel_event=None, conversation_id=None,
        period_start=None, period_end=None):
    """Build source-linked observations from persisted EIE artifacts and messages.

    This function has no filesystem or network access. Text and GPS are accepted
    only from rows already scoped by the repository to one completed EIE run.
    """
    context = tuple(str(value) for value in
        (case_id, evidence_id, work_copy_id, analysis_id, intelligence_run_id))
    if any(not value for value in context):
        raise ValueError("Complete case, evidence, copy, analysis and EIE IDs are required.")
    if not isinstance(max_observations, int) or not 1 <= max_observations <= MAX_OBSERVATIONS:
        raise ValueError("Geospatial observation limit is invalid.")
    bounded_messages = []
    message_map = {}
    message_text_bytes = 0
    source_text_limited = False
    for source_message in messages:
        _check_cancel(cancel_event)
        message = dict(source_message)
        original_text = message.get("text_original")
        if isinstance(original_text, str) and len(original_text) > MAX_MESSAGE_CHARS:
            encoded_length = MAX_TOTAL_MESSAGE_BYTES + 1
        else:
            encoded_length = len(original_text.encode("utf-8")) if isinstance(original_text, str) else 0
        if encoded_length > MAX_MESSAGE_CHARS * 4 or message_text_bytes + encoded_length > MAX_TOTAL_MESSAGE_BYTES:
            message["text_original"] = None
            source_text_limited = True
        else:
            message_text_bytes += encoded_length
        bounded_messages.append(message)
        if message.get("id"):
            message_map[str(message["id"])] = message
    media_map = {str(item["attachment_id"]): item for item in media
                 if item.get("attachment_id")}
    found: dict[str, GeospatialObservation] = {}

    def add(*, kind, status, original, lat=None, lon=None, message=None,
            artifact=None, attachment=None, validation="RANGE_VALID", offset_start=None,
            offset_end=None):
        if len(found) >= max_observations:
            return
        message = message or {}
        artifact = artifact or {}
        attachment = attachment or {}
        if lat is not None and not _valid_pair(lat, lon):
            lat = lon = None
            status = "UNKNOWN_LOCATION"
            validation = "OUT_OF_RANGE_OR_INVALID"
        data = {"case": context[0], "evidence": context[1], "copy": context[2],
            "analysis": context[3], "run": context[4], "type": kind,
            "message": message.get("id"), "reference": artifact.get("source_reference_id"),
            "attachment": attachment.get("attachment_id"), "lat": lat, "lon": lon,
            "start": offset_start if offset_start is not None else artifact.get("start_offset"),
            "end": offset_end if offset_end is not None else artifact.get("end_offset"),
            "original": original}
        observation_id = hashlib.sha256(json.dumps(data, sort_keys=True,
            ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        item = GeospatialObservation(
            observation_id=observation_id, case_id=context[0], evidence_id=context[1],
            work_copy_id=context[2], analysis_id=context[3], intelligence_run_id=context[4],
            observation_type=kind, location_status=status, latitude=lat, longitude=lon,
            value_original=str(original)[:MAX_MESSAGE_CHARS],
            message_id=_optional(message.get("id")),
            conversation_id=_optional(message.get("conversation_id")),
            message_text=message.get("text_original") if isinstance(message.get("text_original"), str) else None,
            source_reference_id=_optional(artifact.get("source_reference_id") or message.get("source_reference_id") or attachment.get("source_reference_id")),
            source_name=_optional(message.get("source_name") or attachment.get("source_name") or artifact.get("source_name")),
            source_sha256=_optional(message.get("source_sha256") or attachment.get("source_sha256") or artifact.get("source_sha256")),
            attachment_id=_optional(attachment.get("attachment_id")),
            attachment_sha256=_optional(attachment.get("sha256")),
            participant_label=_optional(message.get("participant_label")),
            timestamp_original=_optional(message.get("original_timestamp")),
            timestamp_local=_optional(message.get("timestamp_local")),
            timestamp_quality=_optional(message.get("timestamp_quality")),
            conversation_title=_optional(message.get("conversation_title")),
            line_start=message.get("line_start"), line_end=message.get("line_end"),
            start_offset=offset_start if offset_start is not None else artifact.get("start_offset"),
            end_offset=offset_end if offset_end is not None else artifact.get("end_offset"),
            validation_status=validation, limitations=_LIMITATION)
        found.setdefault(observation_id, item)

    for message in bounded_messages:
        _check_cancel(cancel_event)
        if not _within_scope(message, conversation_id, period_start, period_end):
            continue
        raw_text = str(message.get("text_original") or "")
        for match in _GEO_URI.finditer(raw_text):
            lat, lon = _coordinate_pair(match.group(1), match.group(2))
            add(kind="GEO_URI", status="SHARED_LOCATION" if lat is not None else "UNKNOWN_LOCATION",
                original=match.group(0), lat=lat, lon=lon, message=message,
                offset_start=match.start(), offset_end=match.end(),
                validation="RANGE_VALID" if lat is not None else "OUT_OF_RANGE_OR_INVALID")

    for artifact in artifacts:
        _check_cancel(cancel_event)
        artifact_type = str(artifact.get("artifact_type") or "")
        message = message_map.get(str(artifact.get("message_id") or ""), {})
        original = str(artifact.get("value_original") or "")[:MAX_URL_CHARS]
        if artifact_type != "EXIF_GPS_COORDINATE" and not _within_scope(
                message, conversation_id, period_start, period_end):
            continue
        if artifact_type == "COORDINATE_TEXT":
            pair = _normalized_pair(artifact.get("value_normalized"))
            valid = pair is not None and artifact.get("validation_status") == "RANGE_VALID_POTENTIAL_COORDINATE"
            add(kind="COORDINATE_TEXT", status="SHARED_LOCATION" if valid else "UNKNOWN_LOCATION",
                original=original, lat=pair[0] if valid else None, lon=pair[1] if valid else None,
                message=message, artifact=artifact,
                validation="RANGE_VALID" if valid else str(artifact.get("validation_status") or "INVALID_COORDINATES"))
            continue
        elif artifact_type == "URL_TEXT":
            link = _google_maps_link(original)
            if link is None:
                continue
            lat, lon = link
            add(kind="GOOGLE_MAPS_LINK", status="SHARED_LOCATION" if lat is not None else "UNKNOWN_LOCATION",
                original=original, lat=lat, lon=lon, message=message, artifact=artifact,
                validation="RANGE_VALID" if lat is not None else "MAP_LINK_COORDINATES_UNRESOLVED")
            continue
        elif artifact_type == "EXIF_GPS_COORDINATE":
            detail = _json_dict(artifact.get("detail_json"))
            attachment_id = _optional(detail.get("attachment_id"))
            attachment = media_map.get(str(attachment_id or ""), {})
            if attachment_id and not attachment:
                attachment = {"attachment_id": attachment_id}
            if not message.get("id") and attachment.get("observed_message_id"):
                message = {**attachment, "id": attachment.get("observed_message_id"),
                    "source_reference_id": attachment.get("message_source_reference_id"),
                    "source_name": attachment.get("message_source_name"),
                    "source_sha256": attachment.get("message_source_sha256")}
            elif not message.get("id") and attachment.get("conversation_id"):
                message = {**attachment, "id": None,
                    "conversation_id": attachment.get("conversation_id")}
            if not _within_scope(message, conversation_id, period_start, period_end):
                continue
            normalized = _normalized_pair(artifact.get("value_normalized"))
            if normalized is None:
                declared = _json_dict(artifact.get("value_original"))
                normalized = _coordinate_pair(declared.get("latitude"), declared.get("longitude"))
            valid_hash = isinstance(attachment.get("sha256"), str) and re.fullmatch(
                r"[0-9a-fA-F]{64}", attachment["sha256"]) is not None
            valid = normalized is not None and valid_hash
            add(kind="EXIF_GPS", status="DECLARED_METADATA" if valid else "UNKNOWN_LOCATION",
                original=artifact.get("value_original") or "", lat=normalized[0] if valid else None,
                lon=normalized[1] if valid else None, message=message, artifact=artifact,
                attachment=attachment, validation=("EXIF_DECLARED_NOT_AUTHENTICATED" if valid
                    else "INVALID_EXIF_COORDINATES_OR_ATTACHMENT_HASH_MISSING"))
        else:
            continue

    ordered = sorted(found.values(), key=lambda item: (
        item.timestamp_local is None, item.timestamp_local or "",
        item.line_start if item.line_start is not None else 2**63,
        item.observation_id))
    limits = []
    if len(found) >= max_observations:
        limits.append("OBSERVATION_LIMIT")
    if source_text_limited:
        limits.append("MESSAGE_TEXT_LIMIT")
    return tuple(ordered), tuple(limits)


def _google_maps_link(value):
    if not value or len(value) > MAX_URL_CHARS:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or parsed.hostname is None:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        port = parsed.port
        expected_port = 443 if parsed.scheme.lower() == "https" else 80
        if port is not None and port != expected_port:
            return None
        host = parsed.hostname.lower().rstrip(".")
        if host not in _MAP_HOSTS:
            return None
        if host != "maps.app.goo.gl" and not (parsed.path.startswith("/maps") or
                                                (host == "maps.google.com" and parsed.path in {"", "/"})):
            return None
        query = parse_qs(parsed.query, keep_blank_values=False, max_num_fields=32)
        for key in ("q", "query", "ll", "center", "destination"):
            for candidate in query.get(key, ()):
                pair = _first_pair(unquote(candidate))
                if pair:
                    return pair
        path = unquote(parsed.path)
        match = re.search(r"@([-+]?\d{1,2}(?:\.\d+)?),([-+]?\d{1,3}(?:\.\d+)?)(?:[,/]|$)", path)
        if match:
            return _coordinate_pair(match.group(1), match.group(2))
        return (None, None)
    except (ValueError, UnicodeError):
        return None


def _first_pair(value):
    match = _PAIR.search(value)
    return _coordinate_pair(match.group(1), match.group(2)) if match else None


def _normalized_pair(value):
    if not isinstance(value, str):
        return None
    match = _PAIR.fullmatch(value.strip())
    return _coordinate_pair(match.group(1), match.group(2)) if match else None


def _coordinate_pair(latitude, longitude):
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError, OverflowError):
        return None
    return (lat, lon) if _valid_pair(lat, lon) else None


def _valid_pair(latitude, longitude):
    return (isinstance(latitude, (int, float)) and isinstance(longitude, (int, float))
        and math.isfinite(latitude) and math.isfinite(longitude)
        and -90 <= latitude <= 90 and -180 <= longitude <= 180)


def _json_dict(value):
    try:
        result = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return result if isinstance(result, dict) else {}


def _optional(value):
    return str(value) if value not in (None, "") else None


def _within_scope(message, conversation_id, period_start, period_end):
    if conversation_id and message.get("conversation_id") != conversation_id:
        return False
    if period_start or period_end:
        timestamp = message.get("timestamp_local")
        if not isinstance(timestamp, str) or len(timestamp) < 10:
            return False
        local_date = timestamp[:10]
        if period_start and local_date < period_start:
            return False
        if period_end and local_date > period_end:
            return False
    return True


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Geospatial operation was cancelled.")
