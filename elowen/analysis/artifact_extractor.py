"""Bounded, deterministic extraction of textual indicators from parsed messages."""

from __future__ import annotations

import ipaddress
import re


RULE_VERSION = "1.1.0"
_EMAIL = re.compile(r"(?<![\w.+-])[\w.!#$%&'*+/=?^`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")
_URL = re.compile(r"(?i)\bhttps?://[^\s<>\"']{1,2048}")
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
_PHONE = re.compile(r"(?<!\w)\+?\d[\d .()\-]{5,}\d(?!\w)")
_COORDINATES = re.compile(r"(?<![\w.])(-?\d{1,2}(?:\.\d{3,})?)\s*[,; ]\s*(-?\d{1,3}(?:\.\d{3,})?)(?![\w.])")
_FILENAME = re.compile(r"(?i)(?<![\w.-])[^\s<>\"']{1,180}\.(?:jpe?g|png|gif|webp|mp4|mov|3gp|opus|ogg|mp3|m4a|wav|pdf|docx?|xlsx?)(?!\w)")
_DATE_OR_TIME = re.compile(r"(?<!\d)(?:\d{1,4}[./-]\d{1,2}[./-]\d{1,4}|\d{1,2}:\d{2}(?::\d{2})?)(?!\d)")
_HASH = re.compile(r"(?i)(?<![\w])[0-9a-f]{32}(?:[0-9a-f]{8}|[0-9a-f]{32})?(?![\w])")


def extract_artifacts(messages, keywords=()):
    """Return candidate matches with original text and Python character offsets.

    Regex matches are explicitly not treated as identity, ownership, reputation,
    geolocation attribution, or proof that a referenced resource exists.
    """
    rules = (
        ("EMAIL_TEXT", _EMAIL, lambda value: (value.casefold(), "FORMAT_VALID")),
        ("URL_TEXT", _URL, _normalize_url),
        ("IPV4", _IPV4, _normalize_ip),
        ("IPV6", _IPV6, _normalize_ip),
        ("PHONE_TEXT", _PHONE, _normalize_phone),
        ("COORDINATE_TEXT", _COORDINATES, _normalize_coordinates),
        ("FILE_REFERENCE", _FILENAME, lambda value: (value, "TEXT_MATCH")),
    )
    keyword_values = tuple(dict.fromkeys(str(word).strip() for word in keywords if str(word).strip()))
    artifacts = []
    for message in messages:
        text = message["text_original"]
        folded_text, folded_starts, folded_ends = _casefold_with_offsets(text)
        protected_phone_spans = [match.span() for regex in
            (_EMAIL, _URL, _IPV4, _IPV6, _COORDINATES, _FILENAME, _DATE_OR_TIME, _HASH)
            for match in regex.finditer(text)]
        for rule_id, regex, normalize in rules:
            for match in regex.finditer(text):
                if rule_id == "PHONE_TEXT" and any(
                        match.start() < protected_end and match.end() > protected_start
                        for protected_start, protected_end in protected_phone_spans):
                    continue
                original = match.group(0).rstrip(".,;:!?)]}") if rule_id == "URL_TEXT" else match.group(0)
                normalized, validation = normalize(original)
                artifacts.append(_artifact(rule_id, original, normalized, validation, message,
                                           match.start(), match.start() + len(original)))
        for keyword in keyword_values:
            folded_keyword = keyword.casefold()
            start = 0
            while True:
                index = folded_text.find(folded_keyword, start)
                if index < 0:
                    break
                end_index = index + len(folded_keyword)
                source_start = folded_starts[index]
                source_end = folded_ends[end_index - 1]
                artifacts.append(_artifact("KEYWORD_MATCH", text[source_start:source_end],
                    folded_keyword, "TEXT_MATCH", message, source_start, source_end,
                    {"configured_keyword": keyword}))
                start = index + 1
        if message["deleted_indicator"]:
            artifacts.append(_artifact("DELETION_INDICATOR", "deleted_indicator", "true",
                                       "PARSER_INDICATOR", message, None, None))
        if message["edited_indicator"]:
            artifacts.append(_artifact("EDIT_INDICATOR", "edited_indicator", "true",
                                       "PARSER_INDICATOR", message, None, None))
    return artifacts


def _casefold_with_offsets(value):
    folded = []
    starts = []
    ends = []
    for source_offset, character in enumerate(value):
        result = character.casefold()
        for folded_character in result:
            folded.append(folded_character)
            starts.append(source_offset)
            ends.append(source_offset + 1)
    return "".join(folded), starts, ends


def _artifact(rule_id, original, normalized, validation, message, start, end, detail=None):
    return {"rule_id": rule_id, "rule_version": RULE_VERSION,
            "artifact_type": rule_id, "value_original": original,
            "value_normalized": normalized, "validation_status": validation,
            "message_id": message["id"], "source_reference_id": message.get("source_reference_id"),
            "start_offset": start, "end_offset": end, "detail": detail or {}}


def _normalize_url(value):
    return value, "TEXT_ONLY_NOT_VISITED"


def _normalize_ip(value):
    try:
        parsed = ipaddress.ip_address(value)
        return parsed.compressed, "FORMAT_VALID"
    except ValueError:
        return None, "INVALID_ADDRESS_TEXT"


def _normalize_phone(value):
    digits = "".join(character for character in value if character.isdecimal())
    if value.lstrip().startswith("+"):
        normalized = "+" + digits
    else:
        normalized = digits
    return normalized if 7 <= len(digits) <= 15 else None, "FORMAT_PLAUSIBLE_NOT_VERIFIED" if 7 <= len(digits) <= 15 else "UNVALIDATED_TEXT"


def _normalize_coordinates(value):
    parts = re.split(r"\s*[,; ]\s*", value, maxsplit=1)
    try:
        latitude, longitude = map(float, parts)
    except (ValueError, TypeError):
        return None, "UNVALIDATED_TEXT"
    valid = -90 <= latitude <= 90 and -180 <= longitude <= 180
    return (f"{latitude:.8f},{longitude:.8f}" if valid else None,
            "RANGE_VALID_POTENTIAL_COORDINATE" if valid else "OUT_OF_RANGE")
