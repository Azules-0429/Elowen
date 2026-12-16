"""Conservative parser for common Android/iOS WhatsApp chat exports."""

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Optional


PARSER_NAME = "whatsapp_txt"
PARSER_VERSION = "1.2.0"
_HEADER = re.compile(
    r"^(?:\[(?P<bracket>[^\]]+)\]\s*|(?P<plain>\d{1,2}[./-]\d{1,2}[./-]\d{2,4},\s*.+?)\s+-\s+)"
    r"(?P<body>.*)$"
)
_DATE_TIME = re.compile(
    r"^(?P<date>\d{1,2}[./-]\d{1,2}[./-]\d{2,4})[, ]+"
    r"(?P<time>\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)$"
)
_PHONE = re.compile(r"(?<!\w)\+?[0-9][0-9 ().-]{5,}[0-9](?!\w)")
_FILENAME = re.compile(r"[^\s<>\"|]+\.(?:jpe?g|png|gif|webp|mp4|mov|3gp|opus|ogg|mp3|m4a|wav|pdf|docx?|xlsx?|pptx?|txt|csv|zip)", re.I)
_OMITTED = (
    "<media omitted>", "media omitted", "image omitted", "video omitted", "audio omitted",
    "sticker omitted", "<multimedia omitido>", "multimedia omitido", "<medio omitido>",
    "medio omitido", "imagen omitida", "video omitido", "audio omitido", "archivo multimedia omitido",
    "sticker omitido", "<archivo adjunto omitido>", "archivo adjunto omitido",
)


@dataclass
class ParsedMessage:
    line_start: int
    line_end: int
    byte_offset_start: int
    byte_offset_end: int
    original_timestamp: Optional[str]
    timestamp_local: Optional[str]
    timestamp_quality: str
    timestamp_utc: Optional[str]
    participant: Optional[str]
    phone: Optional[str]
    direction: str
    message_type: str
    text_original: str
    deleted_indicator: bool = False
    edited_indicator: bool = False
    call_indicator: bool = False
    attachment_references: list[str] = field(default_factory=list)
    attachment_reference_spans: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class ParseWarning:
    code: str
    message: str
    line_start: int
    line_end: int


@dataclass
class ParseResult:
    messages: list[ParsedMessage]
    warnings: list[ParseWarning]
    participants: list[dict]


def _parse_datetime(raw: str, date_format: str):
    match = _DATE_TIME.match(raw.strip())
    if not match:
        return None, "UNPARSED"
    date, time = match.group("date"), match.group("time")
    parts = re.split(r"[./-]", date)
    first, second = int(parts[0]), int(parts[1])
    selected = date_format.upper()
    if selected not in {"AUTO", "DMY", "MDY"}:
        raise ValueError("date_format must be AUTO, DMY, or MDY")
    if selected == "AUTO":
        if first > 12 and second <= 12:
            selected = "DMY"
        elif second > 12 and first <= 12:
            selected = "MDY"
        elif first > 12 and second > 12:
            return None, "INVALID"
        elif first != second:
            return None, "AMBIGUOUS"
        else:
            selected = "DMY"
    date_order = "%d/%m/%y" if selected == "DMY" else "%m/%d/%y"
    separator = "/" if "/" in date else ("." if "." in date else "-")
    canonical_date = date.replace(separator, "/")
    time_formats = ["%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"]
    clean_time = re.sub(r"\s+", " ", time.strip()).upper()
    clean_time = re.sub(r"(?<=\d)(AM|PM)$", r" \1", clean_time)
    for year_fmt in ("%Y", "%y"):
        fmt_date = date_order.replace("%y", year_fmt)
        for time_fmt in time_formats:
            try:
                parsed = datetime.strptime(f"{canonical_date} {clean_time}", f"{fmt_date} {time_fmt}")
                return parsed.isoformat(sep=" "), "LOCAL_NAIVE"
            except ValueError:
                continue
    return None, "INVALID"


def _validate_parse_options(date_format, owner):
    if not isinstance(date_format, str) or date_format.strip().upper() not in {"AUTO", "DMY", "MDY"}:
        raise ValueError("date_format must be AUTO, DMY, or MDY")
    if owner is not None and not isinstance(owner, str):
        raise ValueError("owner must be an observed participant label or None")
    normalized_owner = owner.strip() if isinstance(owner, str) else None
    if not normalized_owner:
        normalized_owner = None
    return date_format.strip().upper(), normalized_owner


def _header_parts(line: str):
    match = _HEADER.match(line)
    if not match:
        return None
    if match.group("bracket") is not None:
        raw_timestamp = match.group("bracket")
        body = match.group("body")
    else:
        plain = match.group("plain")
        # The plain capture includes its separator; derive only the timestamp.
        raw_timestamp = plain.rsplit(" - ", 1)[0].strip()
        body = match.group("body")
    if not _DATE_TIME.match(raw_timestamp):
        return None
    if ": " in body:
        participant, text = body.split(": ", 1)
        if participant and len(participant) <= 300:
            return raw_timestamp, participant, text
    return raw_timestamp, None, body


def parse_whatsapp_txt(data: bytes, *, date_format="AUTO", owner=None) -> ParseResult:
    """Parse bytes without assigning a timezone or changing message text."""
    if not isinstance(data, bytes):
        raise ValueError("WhatsApp TXT input must be bytes from a verified working copy.")
    date_format, owner = _validate_parse_options(date_format, owner)
    raw_lines = data.splitlines(keepends=True)
    physical, starts, ends, invalid_lines = [], [], [], []
    cursor = 0
    for line_number, raw in enumerate(raw_lines, 1):
        starts.append(cursor)
        cursor += len(raw)
        ends.append(cursor)
        encoding = "utf-8-sig" if line_number == 1 else "utf-8"
        decoded = raw.decode(encoding, errors="replace")
        if "\ufffd" in decoded:
            invalid_lines.append(line_number)
        physical.append(decoded)
    messages: list[ParsedMessage] = []
    message_items = []
    warnings: list[ParseWarning] = []
    current = None
    for line_number in invalid_lines:
        warnings.append(ParseWarning("INVALID_UTF8_SEQUENCE", "Invalid UTF-8 bytes were represented with U+FFFD; source bytes remain unchanged.", line_number, line_number))
    for idx, raw_line in enumerate(physical, 1):
        line = raw_line.rstrip("\r\n")
        parsed_header = _header_parts(line)
        if parsed_header:
            if current:
                current["line_end"] = idx - 1
                current["byte_end"] = starts[idx - 1]
                message_items.append(current)
            timestamp, participant, body = parsed_header
            current = {"line_start": idx, "line_end": idx, "byte_start": starts[idx - 1],
                       "byte_end": ends[idx - 1],
                       "timestamp": timestamp, "participant": participant, "body": body}
        elif current:
            current["body"] += "\n" + line
            current["line_end"] = idx
            current["byte_end"] = ends[idx - 1]
        elif line.strip():
            warnings.append(ParseWarning("UNRECOGNIZED_LINE", "Non-empty line does not match a recognized message header.", idx, idx))
    if current:
        message_items.append(current)
    owner_label = None
    if isinstance(owner, str) and owner.strip():
        observed = {}
        for item in message_items:
            label = item["participant"]
            if label:
                observed.setdefault(label.casefold(), set()).add(label)
        matching_labels = observed.get(owner.strip().casefold(), set())
        if len(matching_labels) == 1:
            owner_label = next(iter(matching_labels))
    messages = [_build_message(item, date_format, owner_label, warnings)
                for item in message_items]
    counts = {}
    first_last = {}
    for message in messages:
        if not message.participant:
            continue
        item = counts.setdefault(message.participant, {"name": message.participant, "phone": message.phone, "message_count": 0, "first_activity": None, "last_activity": None})
        item["message_count"] += 1
        stamp = message.timestamp_local
        if stamp:
            item["first_activity"] = min(filter(None, [item["first_activity"], stamp]), default=stamp)
            item["last_activity"] = max(filter(None, [item["last_activity"], stamp]), default=stamp)
    return ParseResult(messages, warnings, list(counts.values()))


def _build_message(item, date_format, owner, warnings):
    stamp, quality = _parse_datetime(item["timestamp"], date_format)
    if quality in {"AMBIGUOUS", "INVALID", "UNPARSED"}:
        code = "AMBIGUOUS_DATE" if quality == "AMBIGUOUS" else "INVALID_DATE"
        warnings.append(ParseWarning(code, "Original date/time retained; no normalized local timestamp was assigned.", item["line_start"], item["line_end"]))
    body = item["body"]
    participant = item["participant"]
    phone_match = _PHONE.search(participant or "")
    if participant is None:
        direction, kind = "SYSTEM", "SYSTEM"
    elif owner:
        direction = "SENT" if participant.casefold() == owner.strip().casefold() else "RECEIVED"
        kind = "TEXT"
    else:
        direction, kind = "UNKNOWN", "TEXT"
    if any(marker in body.casefold() for marker in _OMITTED):
        kind = "MEDIA_OMITTED"
    elif "messages were deleted" in body.casefold() or "this message was deleted" in body.casefold() or "se eliminó este mensaje" in body.casefold():
        kind = "DELETION_INDICATOR"
    elif re.search(r"\((?:edited|editado)\)\s*$", body.casefold()):
        kind = "EDIT_INDICATOR"
    elif re.search(r"\b(?:voice call|video call|missed call|llamada de voz|llamada de video|videollamada|llamada perdida)\b", body.casefold()):
        kind = "CALL_INDICATOR"
    reference_matches = list(_FILENAME.finditer(body))
    refs = [match.group(0) for match in reference_matches]
    reference_spans = [(match.start(), match.end()) for match in reference_matches]
    return ParsedMessage(item["line_start"], item["line_end"], item["byte_start"], item["byte_end"],
                         item["timestamp"], stamp, quality, None, participant, phone_match.group(0) if phone_match else None,
                         direction, kind, body, kind == "DELETION_INDICATOR", kind == "EDIT_INDICATOR",
                         kind == "CALL_INDICATOR", refs, reference_spans)
