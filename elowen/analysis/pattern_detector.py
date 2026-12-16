"""Versioned deterministic candidate rules; these describe observations only."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


RULES = {
    "MEDIA_MISSING_REFERENCE": "1.0",
    "MEDIA_OMITTED": "1.0",
    "MEDIA_AMBIGUOUS_ASSOCIATION": "1.1",
    "MEDIA_EXTENSION_MISMATCH": "1.0",
    "MEDIA_UNREADABLE": "1.0",
    "DUPLICATE_SHA256": "1.0",
    "PERCEPTUAL_IMAGE_MATCH_CANDIDATE": "1.0",
    "IMAGE_GPS_METADATA_PRESENT": "1.0",
    "IMAGE_EXIF_MESSAGE_DATE_DIFFERENCE": "1.0",
    "MESSAGE_DELETION_INDICATOR": "1.0",
    "MESSAGE_EDIT_INDICATOR": "1.0",
    "AMBIGUOUS_OR_INVALID_DATE": "1.0",
    "TIMESTAMP_NORMALIZATION_INCONSISTENT": "1.0",
    "ACTIVITY_CONCENTRATION": "1.0",
    "CONFIGURED_KEYWORD": "1.0",
    "CROSS_EVIDENCE_ARTIFACT": "1.0",
    "INCOMPLETE_PROVENANCE": "1.0",
}
LIMITATION = "Es un resultado automatizado reproducible que requiere revisión. No establece identidad, autoría, intención, delito ni culpabilidad."


def detect_findings(messages, attachments, warnings, media_results, artifacts, *,
                    duplicate_rows=(), cross_artifacts=(), min_messages_per_hour=25, timezone_name=None,
                    participant_names=None, perceptual_distance_threshold=4, missing_references=()):
    findings = []
    ambiguous_references = {}
    for attachment in attachments:
        for reference in attachment.get("message_references", []):
            if reference.get("match_status") != "AMBIGUOUS_MATCH":
                continue
            item = ambiguous_references.setdefault(reference["reference_id"], {
                "reference": reference, "candidate_members": [], "evidence_ids": []})
            item["candidate_members"].append({"member_name":attachment["original_name"],
                "sha256":attachment.get("sha256")})
            if attachment.get("evidence_id"):
                item["evidence_ids"].append(attachment["evidence_id"])
        if attachment["availability"] == "REFERENCED_MISSING":
            findings.append(_finding("MEDIA_MISSING_REFERENCE", "Referencia multimedia sin adjunto disponible",
                f"La exportación contiene una referencia textual a “{attachment['original_name']}”, pero no se localizó un adjunto asociado en la fuente analizada.",
                "Cuenta filas REFERENCED_MISSING persistidas por el parser.",
                [attachment.get("message_id")], evidence=[attachment.get("evidence_id")]))
        elif attachment["availability"] == "MEDIA_OMITTED":
            findings.append(_finding("MEDIA_OMITTED", "La exportación indica multimedia omitida",
                "El mensaje contiene el marcador de multimedia omitida reconocido por el parser. El contenido binario no está presente.",
                "Indicador literal MEDIA_OMITTED del parser TXT.", [attachment.get("message_id")], evidence=[attachment.get("evidence_id")]))
    for reference_id, item in sorted(ambiguous_references.items()):
        reference=item["reference"]
        findings.append(_finding("MEDIA_AMBIGUOUS_ASSOCIATION", "Asociaci\u00f3n de referencia ambigua",
            f"La menci\u00f3n {reference.get('referenced_name')} coincide con {reference.get('candidate_count')} miembros f\u00edsicos.",
            "Coincidencia literal por nombre produjo varios candidatos; no se eligi\u00f3 un miembro.",
            [reference.get("message_id")], evidence=sorted(set(item["evidence_ids"])),
            detail={"reference_id":reference_id,"source_reference_id":reference.get("source_reference_id"),
                "source_start_offset":reference.get("source_start_offset"),
                "source_end_offset":reference.get("source_end_offset"),
                "normalized_name":reference.get("normalized_name"),
                "candidate_members":sorted({(candidate["member_name"],candidate["sha256"] or "")
                    for candidate in item["candidate_members"]})}))
    for reference in missing_references:
        findings.append(_finding("MEDIA_MISSING_REFERENCE", "Referencia multimedia sin adjunto disponible",
            f'La referencia “{reference["referenced_name"]}” no coincide con un miembro físico de la exportación analizada.',
            "Búsqueda literal de nombre en el inventario ZIP; cero miembros candidatos. No se creó una fila física sin bytes.",
            [reference.get("message_id")], evidence=[reference.get("evidence_id")],
            detail={"source_reference_id":reference.get("source_reference_id"),
                "source_start_offset":reference.get("source_start_offset"),
                "source_end_offset":reference.get("source_end_offset"),
                "normalized_name":reference.get("normalized_name"),
                "candidate_count":0}))

    for media in media_results:
        if any("does not match" in warning for warning in media.get("warnings", [])):
            findings.append(_finding("MEDIA_EXTENSION_MISMATCH", "Extensión y firma multimedia discrepan",
                f"El adjunto {media['filename']} declara {media['extension_declared']} y su firma se detectó como {media['format_detected']}.",
                "Comparación determinista entre extensión declarada y firmas locales reconocidas.",
                [media.get("message_id")], evidence=[media.get("evidence_id")]))
        if media.get("status") == "UNREADABLE":
            findings.append(_finding("MEDIA_UNREADABLE", "Adjunto multimedia no legible por el analizador",
                f"No se pudo leer {media['filename']} con el analizador disponible.",
                "Estado de lectura informado por el decodificador o contenedor.",
                [media.get("message_id")], evidence=[media.get("evidence_id")]))
    image_candidates = [media for media in media_results
        if media.get("status") == "READABLE" and media.get("format_detected") in {"JPEG", "PNG", "GIF", "WEBP"}
        and isinstance(media.get("metadata", {}).get("perceptual_hash_ahash_8x8"), str)
        and media.get("reference_hashes", {}).get("sha256")]
    image_candidates.sort(key=lambda item: (item.get("evidence_id") or "", item.get("filename") or "",
        item["reference_hashes"]["sha256"]))
    for left_index, left in enumerate(image_candidates[:256]):
        try:
            left_hash = int(left["metadata"]["perceptual_hash_ahash_8x8"], 16)
        except (TypeError, ValueError):
            continue
        for right in image_candidates[left_index + 1:256]:
            if left["reference_hashes"]["sha256"] == right["reference_hashes"]["sha256"]:
                continue
            try:
                right_hash = int(right["metadata"]["perceptual_hash_ahash_8x8"], 16)
            except (TypeError, ValueError):
                continue
            distance = (left_hash ^ right_hash).bit_count()
            if distance <= perceptual_distance_threshold:
                findings.append(_finding("PERCEPTUAL_IMAGE_MATCH_CANDIDATE",
                    "Similitud visual candidata entre imágenes",
                    "Dos imágenes presentan hashes promedio similares según el umbral configurado; la coincidencia requiere revisión visual.",
                    "Hash promedio aHash de 8×8 sobre escala de grises con Pillow LANCZOS; distancia de Hamming entre 64 bits.",
                    [left.get("message_id"), right.get("message_id")],
                    evidence=[left.get("evidence_id"), right.get("evidence_id")],
                    detail={"method": "average_hash_8x8", "hamming_distance": distance,
                        "maximum_distance": perceptual_distance_threshold,
                        "images": [{"filename": left.get("filename"), "sha256": left["reference_hashes"]["sha256"]},
                                   {"filename": right.get("filename"), "sha256": right["reference_hashes"]["sha256"]}],
                        "interpretation": "similarity_candidate_not_identity_or_authenticity"}))
    by_digest = defaultdict(list)
    for row in duplicate_rows:
        digest = row.get("sha256")
        if digest:
            by_digest[digest].append(row)
    for digest, rows in by_digest.items():
        entries = sorted({(row.get("evidence_id"), row.get("original_name")) for row in rows})
        evidence_ids = sorted({evidence_id for evidence_id, _ in entries if evidence_id})
        if len(entries) > 1:
            findings.append(_finding("DUPLICATE_SHA256", "Adjuntos con SHA-256 coincidente",
                f"{len(entries)} archivos adjuntos distintos comparten exactamente SHA-256 {digest}.",
                "Igualdad hexadecimal exacta del SHA-256 registrado para adjuntos del mismo caso.",
                [row.get("message_id") for row in rows], evidence=evidence_ids,
                detail={"sha256": digest, "entries": [
                    {"evidence_id": evidence_id, "original_name": name}
                    for evidence_id, name in entries]}))
    by_message = {message["id"]: message for message in messages}
    for media in media_results:
        if media.get("status") != "READABLE" or media.get("format_detected") not in {"JPEG", "PNG", "WEBP", "GIF"}:
            continue
        metadata = media.get("metadata", {})
        gps = metadata.get("gps_coordinates")
        if gps:
            candidate = _finding("IMAGE_GPS_METADATA_PRESENT", "Coordenadas GPS registradas en metadatos",
                f"El archivo {media.get('filename')} contiene coordenadas GPS declaradas por el propio medio.",
                "Lectura local de etiquetas GPS interpretadas por Pillow; los valores embebidos no están autenticados.",
                [media.get("message_id")], evidence=[media.get("evidence_id")],
                detail={"attachment_id": media.get("attachment_id"), "filename": media.get("filename"),
                        "gps_coordinates": gps, "metadata_is_unverified": True})
            candidate["source_reference_ids"] = [media["source_reference_id"]] if media.get("source_reference_id") else []
            findings.append(candidate)
        recorded_date = metadata.get("exif_capture_date")
        message = by_message.get(media.get("message_id"))
        message_time = message.get("timestamp_local") if message else None
        if recorded_date and message_time:
            try:
                exif_date = datetime.strptime(str(recorded_date), "%Y:%m:%d %H:%M:%S")
                message_date = datetime.fromisoformat(str(message_time)).replace(tzinfo=None)
            except (TypeError, ValueError):
                continue
            if exif_date.date() != message_date.date():
                candidate = _finding("IMAGE_EXIF_MESSAGE_DATE_DIFFERENCE",
                    "Fecha EXIF y fecha local del mensaje difieren",
                    f"{media.get('filename')} registra EXIF {exif_date.isoformat(sep=' ')} y el mensaje asociado registra {message_time}.",
                    "Comparación de fecha de calendario interpretada literalmente; no se asigna zona horaria ni se infiere cuál fecha es correcta.",
                    [media.get("message_id")], evidence=[media.get("evidence_id")],
                    detail={"attachment_id": media.get("attachment_id"), "filename": media.get("filename"),
                        "exif_capture_date_original": recorded_date, "message_timestamp_local": message_time,
                        "timezone_inferred": False, "metadata_is_unverified": True})
                candidate["source_reference_ids"] = [media["source_reference_id"]] if media.get("source_reference_id") else []
                findings.append(candidate)
    for artifact in artifacts:
        if artifact["rule_id"] == "DELETION_INDICATOR":
            findings.append(_finding("MESSAGE_DELETION_INDICATOR", "Indicador de eliminación en la exportación",
                "El parser reconoció un literal asociado a un mensaje eliminado en el texto exportado.",
                "Indicador literal conservado por el parser; no recupera un mensaje borrado ni acredita el estado de la base original.",
                [artifact["message_id"]]))
        elif artifact["rule_id"] == "EDIT_INDICATOR":
            findings.append(_finding("MESSAGE_EDIT_INDICATOR", "Indicador de edición en la exportación",
                "El parser reconoció un marcador textual de mensaje editado.",
                "Indicador literal del formato de exportación; no acredita el historial de edición de la base original.",
                [artifact["message_id"]]))
        elif artifact["rule_id"] == "KEYWORD_MATCH":
            findings.append(_finding("CONFIGURED_KEYWORD", "Coincidencia con palabra clave configurada",
                f"Se encontró la palabra clave configurada “{artifact['value_original']}” en un mensaje.",
                "Coincidencia literal sin distinguir mayúsculas/minúsculas según configuración del investigador.",
                [artifact["message_id"]], detail={"artifact_id": artifact.get("id")}))
    date_codes = {"AMBIGUOUS_DATE", "INVALID_DATE", "AMBIGUOUS_LOCAL_TIME", "NONEXISTENT_LOCAL_TIME"}
    for warning in warnings:
        if warning["code"] in date_codes:
            candidate = _finding("AMBIGUOUS_OR_INVALID_DATE", "Fecha ambigua o no válida en la fuente",
                f"El parser registró {warning['code']}: {warning['message']}",
                "Código de advertencia producido por el parser de fecha y zona horaria.", [])
            candidate["detail"].update({"source_reference_id": warning.get("source_reference_id"),
                "source_name": warning.get("source_name"), "source_sha256": warning.get("source_sha256"),
                "warning_code": warning["code"], "line_start": warning.get("line_start"),
                "line_end": warning.get("line_end")})
            candidate["source_reference_ids"] = [warning["source_reference_id"]] if warning.get("source_reference_id") else []
            findings.append(candidate)
    if timezone_name:
        try:
            zone = ZoneInfo(timezone_name)
        except (ZoneInfoNotFoundError, ValueError):
            zone = None
        if zone:
            for message in messages:
                if (not message.get("timestamp_local") or not message.get("timestamp_utc")
                        or message.get("timestamp_quality") != "NORMALIZED_WITH_CONFIGURED_ZONE"):
                    continue
                try:
                    local = datetime.fromisoformat(message["timestamp_local"])
                    utc = datetime.fromisoformat(message["timestamp_utc"])
                    calculated = (local if local.tzinfo else local.replace(tzinfo=zone)).astimezone(timezone.utc)
                except (ValueError, TypeError):
                    continue
                if utc.tzinfo is None or abs((calculated - utc.astimezone(timezone.utc)).total_seconds()) > 1:
                    findings.append(_finding("TIMESTAMP_NORMALIZATION_INCONSISTENT", "La hora UTC no coincide con la zona configurada",
                        "La normalización UTC almacenada no coincide con el timestamp local y la zona IANA de la ejecución.",
                        "Conversión determinista del timestamp local mediante la zona declarada; las horas ambiguas se excluyen.",
                        [message["id"]]))
    concentration = defaultdict(list)
    for message in messages:
        timestamp = message.get("timestamp_local")
        if not timestamp or message.get("timestamp_quality") in {"AMBIGUOUS", "INVALID", "UNKNOWN"}:
            continue
        try:
            hour = datetime.fromisoformat(timestamp).replace(minute=0, second=0, microsecond=0).isoformat()
        except ValueError:
            continue
        concentration[(message.get("participant_id") or "UNKNOWN", hour)].append(message["id"])
    for (participant, hour), ids in concentration.items():
        if len(ids) >= min_messages_per_hour:
            findings.append(_finding("ACTIVITY_CONCENTRATION", "Concentración temporal de mensajes",
                f"Se observaron {len(ids)} mensajes en una hora local para {((participant_names or {}).get(participant) or 'un remitente observado')}.",
                f"Umbral configurable: {min_messages_per_hour} mensajes por hora local; se excluyen fechas no normalizables.",
                ids, detail={"hour_local": hour, "count": len(ids), "threshold": min_messages_per_hour}))
    for match in cross_artifacts:
        findings.append(_finding("CROSS_EVIDENCE_ARTIFACT", "Artefacto textual coincidente en evidencias del mismo caso",
            f"El artefacto {match['artifact_type']} aparece con el mismo valor normalizado en más de una evidencia del caso.",
            "Igualdad normalizada exacta entre resultados de análisis completados del mismo caso; no implica relación entre personas.",
            [match.get("message_id")], evidence=match["evidence_ids"],
            detail={"artifact_type": match["artifact_type"], "value_normalized": match["value_normalized"],
                    "prior_artifact_ids": match["prior_artifact_ids"]}))
    if any(not message.get("source_reference_id") for message in messages):
        findings.append(_finding("INCOMPLETE_PROVENANCE", "Mensajes sin referencia de fuente persistida",
            "Al menos un mensaje no tiene referencia a su fuente de origen en el esquema de análisis.",
            "Comprobación directa de source_reference_id por mensaje.", []))
    return _deduplicate(findings)


def _finding(rule_id, title, description, methodology, message_ids, *, evidence=(), detail=None):
    version = RULES[rule_id]
    identity = {"rule": rule_id, "message_ids": sorted(item for item in message_ids if item),
                "evidence_ids": sorted(item for item in evidence if item), "detail": detail or {}}
    dedupe = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"rule_id": rule_id, "rule_version": version, "title": title,
            "description": description, "methodology": methodology, "message_ids": identity["message_ids"],
            "evidence_ids": identity["evidence_ids"], "detail": detail or {},
            "dedupe_key": dedupe, "finding_type": rule_id, "relevance": "INFORMATIONAL",
            "limitations": LIMITATION}


def _deduplicate(findings):
    unique = {}
    for finding in findings:
        unique.setdefault(finding["dedupe_key"], finding)
    return list(unique.values())
