"""Small UTF-8 vCard 3.0/4.0 parser with bounded input and line provenance."""

from __future__ import annotations

import json
import re


MAX_VCARD_BYTES = 10 * 1024 * 1024
MAX_CONTACTS = 10_000
MAX_LINE_CHARS = 16_384
SUPPORTED_VERSIONS = {"3.0", "4.0"}


def parse_vcards(data: bytes):
    if len(data) > MAX_VCARD_BYTES:
        raise ValueError("VCF exceeds the configured 10 MiB size limit.")
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("VCF must be valid UTF-8 or UTF-8 with BOM.") from exc
    physical = text.splitlines()
    logical = []
    for index, line in enumerate(physical, 1):
        if len(line) > MAX_LINE_CHARS:
            raise ValueError("VCF line exceeds the configured length limit.")
        if line.startswith((" ", "\t")) and logical:
            logical[-1]["value"] += line[1:]
            logical[-1]["end"] = index
        else:
            logical.append({"value": line, "start": index, "end": index})
    contacts = []
    current = None
    for line in logical:
        raw = line["value"]
        upper = raw.upper()
        if upper == "BEGIN:VCARD":
            if current is not None:
                raise ValueError("Nested BEGIN:VCARD is invalid.")
            current = {"start": line["start"], "end": line["end"], "version": None,
                       "names": [], "phones": [], "emails": [], "identifiers": []}
            continue
        if upper == "END:VCARD":
            if current is None:
                raise ValueError("END:VCARD without BEGIN:VCARD.")
            if current["version"] not in SUPPORTED_VERSIONS:
                raise ValueError("Only vCard versions 3.0 and 4.0 are supported.")
            current["name_declared"] = next(iter(current["names"]), None)
            current.pop("names")
            current["phones"] = list(dict.fromkeys(current["phones"]))
            current["emails"] = list(dict.fromkeys(current["emails"]))
            identifiers = {(item["kind"], item["value"]): item for item in current["identifiers"]}
            current["identifiers"] = [identifiers[key] for key in sorted(identifiers)]
            contacts.append(current)
            if len(contacts) > MAX_CONTACTS:
                raise ValueError("VCF contact count exceeds the configured limit.")
            current = None
            continue
        if current is None:
            if raw.strip():
                raise ValueError("Content outside vCard record.")
            continue
        current["end"] = line["end"]
        if ":" not in raw:
            continue
        descriptor, value = raw.split(":", 1)
        key = descriptor.split(";", 1)[0].rsplit(".", 1)[-1].upper()
        value = _unescape(value.strip())
        if key == "VERSION":
            current["version"] = value
        elif key == "FN" and value:
            current["names"].append(value[:512])
        elif key == "N" and value and not current["names"]:
            parts = [_unescape(part) for part in value.split(";")[:5]]
            display = " ".join(part for part in [parts[1] if len(parts) > 1 else "", parts[0]] if part)
            if display:
                current["names"].append(display[:512])
        elif key == "TEL" and value:
            phone = value[4:] if value.lower().startswith("tel:") else value
            current["phones"].append(phone[:128])
        elif key == "EMAIL" and value:
            current["emails"].append(value[:320])
        elif key in {"UID", "IMPP", "X-WA-ID", "X-ABUID"} and value:
            current["identifiers"].append({"kind": key, "value": value[:512]})
    if current is not None:
        raise ValueError("Unclosed vCard record.")
    if not contacts:
        raise ValueError("No compatible vCard records found.")
    return contacts


def _unescape(value):
    return re.sub(r"\\([\\,;nN])", lambda match: "\n" if match.group(1).casefold() == "n" else match.group(1), value)
