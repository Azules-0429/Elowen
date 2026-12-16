"""Reproducible, locally generated forensic report bundles."""

from __future__ import annotations

import hashlib
import html
import json
from dataclasses import asdict
import platform
import sqlite3
import sys
import shutil
import uuid
import textwrap
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from importlib.metadata import version as package_version
from functools import lru_cache

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate,
    CondPageBreak, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus.tableofcontents import TableOfContents
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from elowen.core.analysis_manager import AnalysisManager
from elowen.core.audit_manager import AuditManager
from elowen.core.evidence_manager import EvidenceManager
from elowen.core.integrity import calculate_hashes
from elowen.core.work_copy_manager import WorkCopyManager
from elowen.application.geospatial_service import GeospatialService
from elowen.analysis.cartography import load_natural_earth, simplify_coordinates
from elowen.database.connection import get_connection
from elowen.database.migrations import apply_migrations
from elowen.domain.contracts import InvestigationContext
from elowen.config import APP_VERSION, ASSETS_DIR, APP_SUBTITLE, APP_SLOGAN


V2 = "EIE_CANONICAL_JSON_SHA256_V2"
V1 = "EIE_CANONICAL_JSON_SHA256_V1_LEGACY"
REPORT_FORMAT = "elowen-forensic-report-v1"
_PDF_FONT_REGISTRATION = False
SECTIONS = (
    "Información general del caso", "Información de la evidencia", "Validación de integridad",
    "Metodología", "Herramientas empleadas", "Resultados", "Hallazgos relevantes",
    "Evidencia gráfica", "Conclusiones técnicas", "Anexos",
)


class _ReportDocument(BaseDocTemplate):
    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph) and getattr(flowable, "_report_toc_level", None) is not None:
            text=flowable.getPlainText()
            digest=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
            key=f"report-section-{self.page}-{digest}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(text,key,level=0,closed=False)
            self.notify("TOCEntry",(flowable._report_toc_level,text,self.page,key))


class _PageCountCanvas(Canvas):
    """Add final page totals after ReportLab has laid out the complete report."""

    def __init__(self, *args, page_label="Page", page_of="of", **kwargs):
        super().__init__(*args, **kwargs)
        self._page_label = page_label
        self._page_of = page_of
        self._saved_page_states = []
        self._page_bookmarks = []

    def bookmarkPage(self, key, *args, **kwargs):
        """Defer destination binding until the replay assigns the real page ref."""
        self._bookmarkReference(key)
        self._page_bookmarks.append((key, args, kwargs))

    def showPage(self):
        state = dict(self.__dict__)
        state["_page_bookmarks"] = list(self._page_bookmarks)
        self._saved_page_states.append(state)
        self._page_bookmarks = []
        self._startPage()

    def save(self):
        total = max(1, len(self._saved_page_states))
        for page_number, state in enumerate(self._saved_page_states, 1):
            self.__dict__.update(state)
            for key, args, kwargs in state.get("_page_bookmarks", ()):
                Canvas.bookmarkPage(self, key, *args, **kwargs)
            if page_number > 1:
                self.saveState()
                self.setFont("ElowenSans", 8)
                self.setFillColor(HexColor("#385b46"))
                self.drawRightString(A4[0] - 16 * mm, 8 * mm,
                    f"{self._page_label} {page_number} {self._page_of} {total}")
                self.restoreState()
            Canvas.showPage(self)
        Canvas.save(self)


def _section_heading(text, style, level=0):
    paragraph=Paragraph(_safe(text),style)
    paragraph._report_toc_level=level
    return paragraph


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _safe(value) -> str:
    return html.escape(str(value if value is not None else "—"))


@lru_cache(maxsize=2)
def _report_texts(language):
    if language not in {"es", "en"}:
        language = "es"
    path = ASSETS_DIR / "languages" / f"report_{language}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _t(language, key, **values):
    value = _report_texts(language)[key]
    return value.format(**values) if values else value


_EIE_LIMITATION_TEXT_KEYS = {
    "Automated results are candidate observations, not proof of identity, intent, crime or guilt.":
        "limitation_automated_observations",
    "Group edges are participant-to-conversation; no direct member-to-member edge is inferred.":
        "limitation_group_edges",
    "Local timestamps are not UTC unless explicitly normalized by the source analysis.":
        "limitation_local_timestamps",
}


def _display_methodological_limitations(language, limitations):
    """Localize known EIE-generated notes for display without changing stored values."""
    return [_t(language, _EIE_LIMITATION_TEXT_KEYS[item]) if item in _EIE_LIMITATION_TEXT_KEYS else item
        for item in limitations]


def _display_status(language, status):
    keys = {"CANDIDATE":"candidate", "CONFIRMED":"confirmed", "REJECTED":"rejected",
        "UNDER_REVIEW":"under_review"}
    return _t(language, keys.get(status, "unknown"))


def _counted_label(language, key, count):
    form = "one" if count == 1 else "many"
    return f"{count} {_t(language, key + '_' + form)}"


def _display_code(language, value):
    keys={"OBSERVED":"observed","OBSERVED_ONLY":"observed_only","WHATSAPP_EXPORT_SENDER_LABEL":"sender_label_basis",
        "AVAILABLE":"available","REFERENCED_MISSING":"referenced_missing","MEDIA_OMITTED":"media_omitted",
        "EXACT_NAME_MATCH":"exact_name_match",
        "UNASSOCIATED":"unassociated","AMBIGUOUS_MATCH":"ambiguous_match","READABLE":"readable",
        "SIGNATURE_ONLY":"signature_only","UNKNOWN_FORMAT":"unknown_format","VALID":"valid_status",
        "INVALID":"invalid_status","NOT_EVALUATED":"not_evaluated","VERIFIED":"verified",
        "MODIFIED":"modified","MISSING":"missing","ERROR":"error","RUNNING":"running",
        "COMPLETED":"completed","FAILED":"failed","UNKNOWN":"unknown","UNREADABLE":"unreadable",
        "LIMIT_EXCEEDED":"limit_exceeded","PROVENANCE_MISMATCH":"provenance_mismatch",
        "DECLARED_NAME":"declared_name","OS_ACCOUNT":"os_account",
        "COORDINATE_TEXT":"coordinate_text","GEO_URI":"geo_uri",
        "GOOGLE_MAPS_LINK":"google_maps_link","EXIF_GPS":"exif_gps",
        "SHARED_LOCATION":"shared_location","DECLARED_METADATA":"declared_metadata",
        "UNKNOWN_LOCATION":"unknown_location","ANALYZED":"analyzed",
        "NOT_ANALYZED":"not_analyzed","PARTIAL":"partial",
        "NO_EXTRACTABLE_TEXT":"no_extractable_text","ENCRYPTED":"encrypted",
        "UNSUPPORTED":"unsupported","DAMAGED":"damaged",
        "INTEGRITY_FAILED":"integrity_failed","AMBIGUOUS_ASSOCIATION":"ambiguous_association",
        "CANCELLED":"cancelled","OBSOLETE":"obsolete"}
    raw=str(value if value is not None else "—")
    key=keys.get(raw)
    return _t(language,key) if key else raw


def _document_metadata_labels(language, metadata):
    if not isinstance(metadata, dict):
        return metadata
    labels = {
        "title": "document_metadata_title", "subject": "document_metadata_subject",
        "author": "document_metadata_author", "author_declared": "document_metadata_author",
        "last_modified_by_declared": "document_metadata_last_modified_by",
        "created_declared": "document_metadata_created", "creationdate": "document_metadata_created",
        "modified_declared": "document_metadata_modified", "moddate": "document_metadata_modified",
        "creator": "document_metadata_creator", "creator_declared": "document_metadata_creator",
        "producer": "document_metadata_producer", "keywords": "document_metadata_keywords",
        "pages_detected": "document_metadata_pages",
    }
    localized = {}
    for key, value in metadata.items():
        raw_key = str(key).lower()
        label_key = labels.get(raw_key)
        label = (_t(language, label_key) if label_key else
            str(key).replace("_", " ").strip().capitalize())
        localized[label] = value
    return localized


def _safe_paragraph(value):
    return _safe(value).replace("\n", "<br/>")


def _pdf_renderable_text(value, supported_codepoints, language="en"):
    """Keep PDF glyph rendering safe while annexes retain exact source text."""
    output = []
    for character in str(value if value is not None else "—"):
        codepoint = ord(character)
        if codepoint in supported_codepoints or character in "\r\n\t":
            output.append(character)
        else:
            if language == "es":
                output.append(f"[U+{codepoint:04X} glifo no disponible; original en annexes.json]")
            else:
                output.append(f"[U+{codepoint:04X} unsupported glyph; exact source in annexes.json]")
    return "".join(output)


class ReportEngine:
    """Build and verify an immutable directory containing both report formats."""

    def __init__(self, db_path, evidence_dir, work_copy_dir):
        self.db_path = Path(db_path)
        self.evidence = EvidenceManager(self.db_path, evidence_dir)
        self.work_copies = WorkCopyManager(self.db_path, evidence_dir, work_copy_dir)
        self.analysis = AnalysisManager(self.db_path, evidence_dir, work_copy_dir)
        self.audit = AuditManager(self.db_path)
        apply_migrations(self.db_path)

    def list_cases(self):
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute("SELECT id,case_number,name FROM cases ORDER BY case_number")]

    def list_evidences(self, case_id):
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute("SELECT id,filename FROM evidences WHERE case_id=? ORDER BY imported_at DESC", (case_id,))]

    def list_analyses(self, case_id, evidence_id):
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute("SELECT id,status,started_at_utc,parser FROM analysis_runs WHERE case_id=? AND evidence_id=? AND status='COMPLETED' ORDER BY started_at_utc DESC", (case_id, evidence_id))]

    def list_intelligence_runs(self, analysis_id):
        with closing(get_connection(self.db_path)) as connection:
            return [dict(row) for row in connection.execute("SELECT id,status,started_at_utc,result_sha256,result_hash_version FROM intelligence_runs WHERE analysis_id=? AND status='COMPLETED' ORDER BY started_at_utc DESC", (analysis_id,))]

    def _load_scope_config(self, analysis_id, intelligence_run_id):
        with closing(get_connection(self.db_path)) as connection:
            row=connection.execute("SELECT config_json FROM intelligence_runs WHERE id=? AND analysis_id=? AND status='COMPLETED'",
                (intelligence_run_id,analysis_id)).fetchone()
        if not row:
            raise ValueError("La ejecución EIE no corresponde al análisis seleccionado o no está completada.")
        return json.loads(row["config_json"])

    def list_messages(self, analysis_id, intelligence_run_id):
        """Return safe UI labels and stable IDs for messages in the selected EIE scope."""
        selected = self._load_scope_config(analysis_id, intelligence_run_id)
        messages = self._messages_for_scope(analysis_id, selected)
        return [{"id": row["id"], "label": f"{row['original_timestamp'] or row['timestamp_local'] or '—'} · {row['direction']} · {row['participant_name'] or '—'} · L{row['line_start']}-{row['line_end']} · {row['text_original'][:120]}"}
            for row in messages]

    def list_multimedia_artifacts(self, analysis_id, intelligence_run_id):
        with closing(get_connection(self.db_path)) as connection:
            rows = connection.execute("""SELECT da.id,da.artifact_type,da.sequence,da.timestamp_seconds,
                da.payload_sha256,a.original_name FROM multimedia_derived_artifacts da
                JOIN intelligence_runs ir ON ir.id=da.intelligence_run_id
                JOIN attachments a ON a.id=da.attachment_id
                WHERE da.intelligence_run_id=? AND ir.analysis_id=?
                ORDER BY a.original_name,da.artifact_type,da.sequence""", (intelligence_run_id, analysis_id)).fetchall()
        return [dict(row) for row in rows]

    def _load_document_results(self, selected):
        """Load the latest document result per physical attachment in this exact scope."""
        record = selected["record"]
        attachments = selected["scope_data"]["attachments"]
        attachment_ids = sorted({str(row["id"]) for row in attachments})
        if not attachment_ids:
            return {"records": [], "history_count": 0, "scope_attachment_count": 0}
        attachment_id_set = set(attachment_ids)
        attachment_hashes = {str(row["id"]): row.get("sha256") for row in attachments}
        latest = {}; history_count = 0
        with closing(get_connection(self.db_path)) as connection:
            cursor = connection.execute("""SELECT d.id,d.case_id,d.evidence_id,d.work_copy_id,d.analysis_id,
                    d.attachment_id,d.source_sha256,d.detected_format,d.status,d.analyzer_version,
                    d.metadata_json,d.text_sections_json,d.tables_json,d.warnings_json,d.limitations_json,
                    d.created_at_utc,d.actor
                FROM document_analysis_results d JOIN attachments a ON a.id=d.attachment_id
                    AND a.analysis_id=?
                WHERE d.case_id=? AND d.evidence_id=? AND d.work_copy_id=? AND d.analysis_id=?
                ORDER BY d.attachment_id,d.created_at_utc DESC,d.id DESC""",
                (record["analysis_id"], record.get("selected_case_id", record["id"]),
                 record["evidence_id"], record["work_copy_id"], record["analysis_id"]))
            for source in cursor:
                if str(source["attachment_id"]) not in attachment_id_set:
                    continue
                history_count += 1
                item = dict(source)
                attachment_key = str(item["attachment_id"])
                if attachment_key in latest:
                    continue
                expected_hash = attachment_hashes.get(attachment_key)
                item["provenance_valid"] = (isinstance(expected_hash, str)
                    and item["source_sha256"].casefold() == expected_hash.casefold())
                for field in ("metadata", "text_sections", "tables", "warnings", "limitations"):
                    item[field] = json.loads(item.pop(f"{field}_json"))
                latest[attachment_key] = item
        return {"records": list(latest.values()), "history_count": history_count,
            "scope_attachment_count": len(attachment_ids)}

    def generate(self, *, case_id, evidence_id, analysis_id, intelligence_run_id,
                 output_parent, actor, conclusion="", language="es", selected_message_ids=(),
                 selected_multimedia_artifact_ids=None):
        actor = actor.strip() if isinstance(actor, str) else ""
        if not actor:
            raise ValueError("Se requiere identificar al operador del informe.")
        selected = self._load_selection(case_id, evidence_id, analysis_id, intelligence_run_id)
        selected["document_results"] = self._load_document_results(selected)
        all_media_artifacts = selected["media_derived_artifacts"]
        if selected_multimedia_artifact_ids is not None:
            chosen = set(selected_multimedia_artifact_ids)
            available = {item["id"] for item in all_media_artifacts}
            if not chosen <= available:
                raise ValueError("One or more selected multimedia derivatives are outside the selected report run.")
            selected["media_derived_artifacts"] = [item for item in all_media_artifacts if item["id"] in chosen]
        selected["multimedia_artifact_selection"] = {"total": len(all_media_artifacts),
            "included": len(selected["media_derived_artifacts"]),
            "selected_ids": [item["id"] for item in selected["media_derived_artifacts"]]}
        language = language if language in {"es", "en"} else "es"
        selected_messages = self._selected_messages(selected, selected_message_ids)
        provenance = self.analysis.verify_analysis_provenance(analysis_id, actor=actor)
        if not provenance["verified"]:
            raise ValueError("La procedencia de la evidencia o de la copia de trabajo no se pudo verificar.")
        report_context = InvestigationContext(
            case_id=str(selected["record"].get("selected_case_id", selected["record"]["id"])),
            evidence_id=str(selected["record"]["evidence_id"]),
            work_copy_id=str(selected["record"]["work_copy_id"]),
            analysis_id=str(analysis_id), intelligence_run_id=str(intelligence_run_id),
            conversation_id=(str(selected["scope"]["conversation_id"])
                if selected["scope"].get("conversation_id") is not None else None),
            period_start=selected["scope"].get("start_local_date"),
            period_end=selected["scope"].get("end_local_date"))
        selected["geospatial_result"] = GeospatialService(
            self.db_path, provenance_verifier=self.analysis.verify_analysis_provenance,
            audit=self.audit).inspect_run(report_context, actor=actor)
        audit_before = self.audit.verify_chain()
        if not audit_before["valid"]:
            raise ValueError("La cadena de auditoría no es válida; no se generó el informe.")

        report_id = uuid.uuid4().hex
        generated_at = datetime.now(timezone.utc).isoformat()
        parent = Path(output_parent).expanduser().resolve()
        parent.mkdir(parents=True, exist_ok=True)
        bundle = parent / f"elowen_report_{report_id}"
        bundle.mkdir(exist_ok=False)
        charts = self._make_charts(selected, bundle, language)
        selected["actor"] = actor
        payload = self._report_payload(selected, report_id, generated_at, audit_before, provenance, charts,
            conclusion, language, selected_messages)
        annex = bundle / "annexes.json"
        annex.write_bytes(_canonical(payload["annexes"]))
        html_path = bundle / "report.html"
        html_path.write_text(self._render_html(payload), encoding="utf-8", newline="\n")
        pdf_path = bundle / "report.pdf"
        self._render_pdf(pdf_path, payload, charts)
        files = {}
        for path in [html_path, pdf_path, annex, *charts.values()]:
            files[path.relative_to(bundle).as_posix()] = {"sha256": _sha256(path), "size_bytes": path.stat().st_size}
        # Stable analytical digest: deliberately excludes generated IDs, timestamps, file bytes,
        # audit heads and document metadata. The EIE digest remains the authoritative analysis hash.
        content_sha = hashlib.sha256(_canonical({"analytical_result_sha256": selected["run"]["result_sha256"],
            "analytical_hash_version": selected["run"]["result_hash_version"], "report_schema": REPORT_FORMAT})).hexdigest()
        manifest = {"format": REPORT_FORMAT, "report_id": report_id, "generated_at_utc": generated_at,
            "selected_provenance": {"case_id": case_id, "evidence_id": evidence_id, "analysis_id": analysis_id,
                "intelligence_run_id": intelligence_run_id},
            "analytical_result": {"sha256": selected["run"]["result_sha256"],
                "algorithm": selected["run"]["result_hash_version"], "reference_sha256": content_sha},
            "hash_scope_note": "reference_sha256 es una referencia estable derivada del SHA-256 EIE, su versión y el esquema del informe; cada archivo exportado tiene su propio SHA-256 y puede variar por fecha, ID o metadatos de generación.",
            "files": files}
        manifest_path = bundle / "manifest.json"
        manifest_path.write_bytes(_canonical(manifest))
        manifest_sha = _sha256(manifest_path)
        integrity = {"format": "elowen-integrity-manifest-v1", "manifest_sha256": manifest_sha,
            "manifest_algorithm": "SHA-256", "files": files,
            "scope_note": "Este manifiesto separado no se auto-hashea; verifique su hash SHA-256 y luego los archivos enumerados."}
        (bundle / "integrity.json").write_bytes(_canonical(integrity))

        # Audit the final export hashes. The report records the verified chain head immediately before generation.
        event = self.audit.record_event("REPORT_GENERATED", actor, case_id=case_id, evidence_id=evidence_id,
            details={"report_id": report_id, "intelligence_run_id": intelligence_run_id,
                "result_sha256": selected["run"]["result_sha256"],
                "result_hash_version": selected["run"]["result_hash_version"],
                "manifest_sha256": manifest_sha, "analytical_reference_sha256": content_sha,
                "files": {name: value["sha256"] for name, value in files.items()}})
        with closing(get_connection(self.db_path)) as connection, connection:
            connection.execute("""INSERT INTO report_generations
                (id,case_id,evidence_id,analysis_id,intelligence_run_id,result_sha256,result_hash_version,
                 analytical_reference_sha256,manifest_sha256,output_directory,generated_at_utc,generated_by,audit_event_id,audit_event_hash)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (report_id, case_id, evidence_id, analysis_id, intelligence_run_id,
                 selected["run"]["result_sha256"], selected["run"]["result_hash_version"], content_sha,
                 manifest_sha, str(bundle), generated_at, actor, event["event_id"], event["event_hash"]))
        return {"report_id": report_id, "output_directory": bundle, "manifest_sha256": manifest_sha,
                "analytical_reference_sha256": content_sha, "files": files, "audit_event_hash": event["event_hash"]}

    def verify_bundle(self, bundle_path):
        bundle = Path(bundle_path).expanduser().resolve()
        manifest_path = bundle / "manifest.json"
        integrity_path = bundle / "integrity.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        integrity = json.loads(integrity_path.read_text(encoding="utf-8"))
        if manifest.get("format") != REPORT_FORMAT or integrity.get("format") != "elowen-integrity-manifest-v1":
            raise ValueError("Formato de paquete Elowen desconocido.")
        if integrity.get("manifest_algorithm") != "SHA-256" or integrity.get("files") != manifest.get("files"):
            return {"valid": False, "reason": "INTEGRITY_MANIFEST_CONTENT_MISMATCH", "files_checked": 0}
        actual_manifest_hash = _sha256(manifest_path)
        if actual_manifest_hash != integrity.get("manifest_sha256"):
            return {"valid": False, "reason": "MANIFEST_HASH_MISMATCH", "files_checked": 0}
        checked = 0
        for relative, expected in manifest.get("files", {}).items():
            path = (bundle / relative).resolve()
            if not path.is_relative_to(bundle) or not path.is_file():
                return {"valid": False, "reason": "FILE_MISSING_OR_INVALID_PATH", "file": relative, "files_checked": checked}
            if _sha256(path) != expected.get("sha256") or path.stat().st_size != expected.get("size_bytes"):
                return {"valid": False, "reason": "FILE_HASH_MISMATCH", "file": relative, "files_checked": checked}
            checked += 1
        with closing(get_connection(self.db_path)) as connection:
            row = connection.execute("SELECT * FROM report_generations WHERE id=?", (manifest.get("report_id"),)).fetchone()
            run = connection.execute("SELECT result_sha256,result_hash_version,status FROM intelligence_runs WHERE id=?",
                (manifest["selected_provenance"]["intelligence_run_id"],)).fetchone()
            evidence = connection.execute("SELECT id,md5,sha1,sha256 FROM evidences WHERE id=?",
                (manifest["selected_provenance"]["evidence_id"],)).fetchone()
            analysis = connection.execute("SELECT work_copy_id FROM analysis_runs WHERE id=?",
                (manifest["selected_provenance"]["analysis_id"],)).fetchone()
            work_copy = connection.execute("SELECT id,md5,sha1,sha256 FROM work_copies WHERE id=?",
                (analysis["work_copy_id"],)).fetchone() if analysis else None
        if not row or not run:
            return {"valid": False, "reason": "PROVENANCE_RECORD_MISSING", "files_checked": checked}
        if not evidence or not work_copy:
            return {"valid": False, "reason": "SOURCE_PROVENANCE_MISSING", "files_checked": checked}
        try:
            preserved_hashes = calculate_hashes(self.evidence.get_stored_file(evidence["id"]))
            copy_hashes = calculate_hashes(self.work_copies.get_work_copy_path(work_copy["id"]))
        except (OSError, ValueError):
            return {"valid": False, "reason": "SOURCE_PROVENANCE_UNAVAILABLE", "files_checked": checked}
        if any(preserved_hashes.get(name) != evidence[name] for name in ("md5", "sha1", "sha256")):
            return {"valid": False, "reason": "PRESERVED_EVIDENCE_HASH_MISMATCH", "files_checked": checked}
        if any(copy_hashes.get(name) != work_copy[name] for name in ("md5", "sha1", "sha256")):
            return {"valid": False, "reason": "WORK_COPY_HASH_MISMATCH", "files_checked": checked}
        expected_run = manifest["analytical_result"]
        expected_content_sha = hashlib.sha256(_canonical({"analytical_result_sha256": expected_run["sha256"],
            "analytical_hash_version": expected_run["algorithm"], "report_schema": REPORT_FORMAT})).hexdigest()
        provenance_ids = manifest["selected_provenance"]
        if (row["manifest_sha256"] != actual_manifest_hash or row["result_sha256"] != expected_run["sha256"]
                or row["result_hash_version"] != expected_run["algorithm"]
                or row["analytical_reference_sha256"] != expected_run.get("reference_sha256")
                or expected_run.get("reference_sha256") != expected_content_sha
                or row["case_id"] != provenance_ids.get("case_id")
                or row["evidence_id"] != provenance_ids.get("evidence_id")
                or row["analysis_id"] != provenance_ids.get("analysis_id")
                or row["intelligence_run_id"] != provenance_ids.get("intelligence_run_id")
                or run["result_sha256"] != expected_run["sha256"] or run["result_hash_version"] != expected_run["algorithm"]
                or run["status"] != "COMPLETED"):
            return {"valid": False, "reason": "ANALYTICAL_PROVENANCE_MISMATCH", "files_checked": checked}
        event = self.audit.get_event(row["audit_event_id"])
        chain = self.audit.verify_chain()
        if not event or event.get("event_hash") != row["audit_event_hash"] or not chain["valid"]:
            return {"valid": False, "reason": "AUDIT_VERIFICATION_FAILED", "files_checked": checked}
        details = json.loads(event["details_json"])
        listed_hashes = {name: item["sha256"] for name, item in manifest.get("files", {}).items()}
        if (details.get("manifest_sha256") != actual_manifest_hash
                or details.get("report_id") != manifest.get("report_id")
                or details.get("intelligence_run_id") != provenance_ids.get("intelligence_run_id")
                or details.get("result_sha256") != expected_run["sha256"]
                or details.get("result_hash_version") != expected_run["algorithm"]
                or details.get("files") != listed_hashes):
            return {"valid": False, "reason": "AUDIT_REPORT_REFERENCE_MISMATCH", "files_checked": checked}
        annex = json.loads((bundle / "annexes.json").read_text(encoding="utf-8"))
        if (annex.get("analytical_result", {}).get("sha256") != expected_run["sha256"]
                or annex.get("analytical_result", {}).get("algorithm") != expected_run["algorithm"]):
            return {"valid": False, "reason": "ANNEX_ANALYTICAL_REFERENCE_MISMATCH", "files_checked": checked}
        return {"valid": True, "reason": None, "files_checked": checked, "manifest_sha256": actual_manifest_hash,
                "analytical_result_sha256": expected_run["sha256"], "analytical_hash_version": expected_run["algorithm"],
                "preserved_evidence_sha256": evidence["sha256"], "working_copy_sha256": work_copy["sha256"],
                "audit_event_hash": event["event_hash"], "audit_chain_head": chain["head_hash"]}

    def _load_selection(self, case_id, evidence_id, analysis_id, intelligence_run_id):
        with closing(get_connection(self.db_path)) as connection:
            row = connection.execute("""SELECT c.*, c.id AS selected_case_id, e.id AS evidence_id, a.id AS analysis_id,
                wc.id AS work_copy_id, e.evidence_type AS evidence_file_type,
                e.filename,e.size_bytes,e.imported_at,e.imported_by,e.md5,e.sha1,e.sha256 AS evidence_sha256,
                e.integrity_status,e.stored_path, a.work_copy_id,a.parser,a.parser_version,a.configuration_json,a.source_hashes_json,
                a.started_at_utc AS analysis_started,a.finished_at_utc,a.status AS analysis_status,
                wc.sha256 AS copy_sha256,wc.md5 AS copy_md5,wc.sha1 AS copy_sha1,wc.created_at AS copy_created,wc.created_by AS copy_operator,
                ir.id AS run_id,ir.status AS run_status,ir.result_sha256,ir.result_hash_version,ir.engine_version,ir.config_sha256,ir.config_json,ir.summary_json,ir.started_at_utc AS run_started,ir.completed_at_utc
                FROM cases c JOIN evidences e ON e.case_id=c.id JOIN analysis_runs a ON a.case_id=c.id AND a.evidence_id=e.id
                JOIN work_copies wc ON wc.id=a.work_copy_id AND wc.evidence_id=e.id
                JOIN intelligence_runs ir ON ir.case_id=c.id AND ir.analysis_id=a.id AND ir.evidence_id=e.id
                WHERE c.id=? AND e.id=? AND a.id=? AND ir.id=?""",
                (case_id, evidence_id, analysis_id, intelligence_run_id)).fetchone()
            if not row:
                raise ValueError("Caso, evidencia, análisis y ejecución EIE no forman una misma procedencia.")
            data = dict(row)
            if data["analysis_status"] != "COMPLETED" or data["run_status"] != "COMPLETED":
                raise ValueError("El análisis y la ejecución EIE deben estar completados.")
            if not data["result_sha256"] or data["result_hash_version"] not in {V1, V2}:
                raise ValueError("La ejecución no contiene un SHA-256 EIE reconocido.")
            data["summary"] = json.loads(data.pop("summary_json"))
            data["analysis_config"] = json.loads(data.pop("configuration_json"))
            data["source_hashes"] = json.loads(data.pop("source_hashes_json"))
            data["eie_config"] = json.loads(data.pop("config_json"))
            run = {"id": data.pop("run_id"), "result_sha256": data.pop("result_sha256"),
                "result_hash_version": data.pop("result_hash_version"), "engine_version": data.pop("engine_version"),
                "config_sha256": data.pop("config_sha256"), "started_at_utc": data.pop("run_started"),
                "completed_at_utc": data.pop("completed_at_utc")}
            findings = [dict(item) for item in connection.execute("""SELECT id,finding_type,origin,title,description,methodology,
                relevance,review_status,observations,limitations,rule_id,rule_version FROM findings
                WHERE intelligence_run_id=? ORDER BY finding_type,title,id""", (intelligence_run_id,))]
            artifacts = [dict(item) for item in connection.execute("""SELECT ia.id,ia.artifact_type,ia.rule_id,ia.rule_version,ia.value_normalized,
                ia.value_original,ia.validation_status,ia.source_reference_id,ia.message_id,ia.start_offset,ia.end_offset,ia.limitations,
                ia.warnings_json,ia.detail_json,sr.source_name,sr.source_sha256,m.line_start,m.line_end
                FROM intelligence_artifacts ia LEFT JOIN source_references sr ON sr.id=ia.source_reference_id
                LEFT JOIN messages m ON m.id=ia.message_id
                WHERE ia.intelligence_run_id=? ORDER BY ia.artifact_type,ia.rule_id,ia.id""", (intelligence_run_id,))]
            warnings = [dict(item) for item in connection.execute("""SELECT w.code,w.message,w.line_start,w.line_end,
                sr.id AS source_reference_id,sr.source_name,sr.source_sha256 FROM parser_warnings w
                LEFT JOIN source_references sr ON sr.id=w.source_reference_id
                WHERE w.analysis_id=? ORDER BY w.code,w.line_start,w.id""", (analysis_id,))]
            for finding in findings:
                finding["sources"] = [dict(source) for source in connection.execute("""SELECT fs.source_reference_id,fs.message_id,fs.artifact_id,
                    sr.source_name,sr.source_sha256,m.line_start,m.line_end,m.original_timestamp,m.direction,m.text_original,
                    m.conversation_id,c.title AS conversation_title FROM finding_sources fs
                    LEFT JOIN source_references sr ON sr.id=fs.source_reference_id LEFT JOIN messages m ON m.id=fs.message_id
                    LEFT JOIN conversations c ON c.id=m.conversation_id WHERE fs.finding_id=? ORDER BY sr.source_name,m.line_start,fs.id""", (finding["id"],))]
                finding["evidence_ids"] = [item[0] for item in connection.execute(
                    "SELECT evidence_id FROM finding_evidence WHERE finding_id=? ORDER BY evidence_id", (finding["id"],))]
            source_references = [dict(item) for item in connection.execute("SELECT id,source_name,source_kind,source_sha256 FROM source_references WHERE analysis_id=? ORDER BY source_kind,source_name,id", (analysis_id,))]
            conversations = [dict(item) for item in connection.execute("""SELECT c.id,c.title,c.conversation_type,c.classification_basis,c.source_name,
                COUNT(DISTINCT m.id) AS message_count,COUNT(DISTINCT m.participant_id) AS participant_count
                FROM conversations c LEFT JOIN messages m ON m.conversation_id=c.id WHERE c.analysis_id=?
                GROUP BY c.id ORDER BY c.source_name,c.title,c.id""", (analysis_id,))]
            participants = [dict(item) for item in connection.execute("""SELECT p.id,p.name,p.phone,p.source_identifier,p.message_count,p.first_activity,p.last_activity,
                c.id AS conversation_id,c.title AS conversation_title,c.source_name FROM participants p JOIN conversations c ON c.id=p.conversation_id
                WHERE p.analysis_id=? ORDER BY c.source_name,c.title,p.name,p.id""", (analysis_id,))]
            contacts = [dict(item) for item in connection.execute("""SELECT ct.id,ct.contact_kind,ct.identification_basis,ct.source_reference_id,
                sr.source_name,sr.source_sha256,p.id AS participant_id,p.name AS participant_name,p.phone,p.source_identifier,
                c.title AS conversation_title FROM contacts ct JOIN participants p ON p.id=ct.participant_id
                LEFT JOIN source_references sr ON sr.id=ct.source_reference_id LEFT JOIN conversations c ON c.id=p.conversation_id
                WHERE ct.analysis_id=? ORDER BY p.name,ct.contact_kind,ct.id""", (analysis_id,))]
            groups = [dict(item) for item in connection.execute("""SELECT g.id,g.name,g.membership_completeness,c.id AS conversation_id,c.title AS conversation_title,
                COUNT(gm.participant_id) AS observed_member_count FROM groups g JOIN conversations c ON c.id=g.conversation_id
                LEFT JOIN group_members gm ON gm.group_id=g.id WHERE g.analysis_id=? GROUP BY g.id ORDER BY g.name,g.id""", (analysis_id,))]
            group_members = [dict(item) for item in connection.execute("""SELECT g.id AS group_id,p.name,p.phone,gm.basis FROM group_members gm
                JOIN groups g ON g.id=gm.group_id JOIN participants p ON p.id=gm.participant_id WHERE g.analysis_id=? ORDER BY g.id,p.name""", (analysis_id,))]
            message_directions = {item["direction"]:item["count"] for item in connection.execute("SELECT direction,COUNT(*) AS count FROM messages WHERE analysis_id=? GROUP BY direction",(analysis_id,))}
            for direction in ("SENT","RECEIVED","SYSTEM","UNKNOWN"): message_directions.setdefault(direction,0)
            attachments = [dict(item) for item in connection.execute("""SELECT a.id,a.original_name,a.media_type,a.size_bytes,a.md5,a.sha1,a.sha256,a.availability,
                a.source_reference_id,s.source_name,s.source_sha256,a.message_id,m.line_start,m.line_end,m.timestamp_local,a.conversation_id,c.title AS conversation_title
                FROM attachments a LEFT JOIN source_references s ON s.id=a.source_reference_id LEFT JOIN messages m ON m.id=a.message_id
                LEFT JOIN conversations c ON c.id=a.conversation_id WHERE a.analysis_id=? ORDER BY c.title,a.original_name,a.id""", (analysis_id,))]
            attachment_references = [dict(item) for item in connection.execute("""SELECT r.reference_id,r.attachment_id,
                r.message_id,r.conversation_id,r.source_reference_id,r.referenced_name,r.match_status,r.candidate_count,
                sr.source_name,sr.source_sha256,m.line_start,m.line_end,c.title AS conversation_title,
                a.original_name AS physical_member_name,a.sha256 AS physical_sha256
                FROM attachment_message_references r JOIN messages m ON m.id=r.message_id
                JOIN conversations c ON c.id=r.conversation_id
                LEFT JOIN source_references sr ON sr.id=r.source_reference_id
                LEFT JOIN attachments a ON a.id=r.attachment_id
                WHERE r.analysis_id=? ORDER BY sr.source_name,m.line_start,r.reference_id,a.original_name""", (analysis_id,))]
            media_results = [dict(item) for item in connection.execute("""SELECT mr.attachment_id,mr.format_detected,mr.extension_declared,mr.status,
                mr.metadata_json,mr.warnings_json,a.original_name,a.sha256 AS attachment_sha256 FROM multimedia_results mr
                JOIN attachments a ON a.id=mr.attachment_id WHERE mr.intelligence_run_id=? ORDER BY a.original_name,mr.attachment_id""", (intelligence_run_id,))]
            for item in media_results:
                item["metadata"] = json.loads(item.pop("metadata_json")); item["warnings"] = json.loads(item.pop("warnings_json"))
            media_derived = [dict(item) for item in connection.execute("""SELECT da.id,da.attachment_id,da.artifact_type,
                da.sequence,da.timestamp_seconds,da.media_sha256,da.payload_sha256,da.mime_type,da.payload,da.metadata_json,
                a.original_name,a.sha256 AS attachment_sha256 FROM multimedia_derived_artifacts da
                JOIN attachments a ON a.id=da.attachment_id WHERE da.intelligence_run_id=?
                ORDER BY a.original_name,da.artifact_type,da.sequence""", (intelligence_run_id,))]
            for item in media_derived:
                if (item["media_sha256"] != item["attachment_sha256"] or
                        hashlib.sha256(item["payload"]).hexdigest() != item["payload_sha256"] or
                        item["mime_type"] != "image/png"):
                    raise ValueError("A stored multimedia derivative failed integrity or source-provenance validation.")
                item["metadata"] = json.loads(item.pop("metadata_json"))
        tables = self._load_report_tables(analysis_id, data["eie_config"], conversations, participants, contacts, groups,
            group_members, message_directions, attachments, attachment_references, artifacts, findings, warnings)
        for item in artifacts:
            item["warnings"] = json.loads(item.pop("warnings_json") or "[]")
            item["detail"] = json.loads(item.pop("detail_json") or "{}")
        return {"record": data, "run": run, "summary": data["summary"], "eie_config": data["eie_config"],
            "findings": findings, "artifacts": artifacts, "warnings": warnings,"source_references":source_references,
            "media_results":media_results,"media_derived_artifacts":media_derived,
            "analysis_data":tables["analysis"],"scope_data":tables["scope"],"scope":tables["scope_info"]}

    def _load_report_tables(self, analysis_id, config, conversations, participants, contacts, groups,
                            group_members, message_directions, attachments, attachment_references,
                            artifacts, findings, warnings):
        messages=self._messages_for_scope(analysis_id,config)
        conversation_id=config.get("conversation_id")
        scope_conversations=[item for item in conversations if not conversation_id or item["id"]==conversation_id]
        scope_conv_ids={item["id"] for item in scope_conversations}
        scope_participants=[item for item in participants if item["conversation_id"] in scope_conv_ids]
        scope_participant_ids={item["id"] for item in scope_participants}
        scope_contacts=[item for item in contacts if item["participant_id"] in scope_participant_ids]
        scope_groups=[item for item in groups if item["conversation_id"] in scope_conv_ids]
        selected_message_ids={item["id"] for item in messages}
        scope_reference_ids={item["reference_id"] for item in attachment_references
                             if item["message_id"] in selected_message_ids}
        scope_references=[item for item in attachment_references if item["reference_id"] in scope_reference_ids]
        if conversation_id or config.get("start_local_date") or config.get("end_local_date"):
            referenced_attachment_ids={item["attachment_id"] for item in scope_references if item["attachment_id"]}
            scope_attachments=[item for item in attachments if item["id"] in referenced_attachment_ids
                or item.get("message_id") in selected_message_ids]
        else:
            scope_attachments=attachments
        if conversation_id:
            scope_source_names={item["source_name"] for item in scope_conversations}
            scope_warnings=[item for item in warnings if item.get("source_name") in scope_source_names]
        elif config.get("start_local_date") or config.get("end_local_date"):
            # Parser warnings do not carry a reliable timestamp and cannot be
            # attributed to a date-filtered subset.
            scope_warnings=[]
        else:
            scope_warnings=warnings
        # Artifacts and findings are already constrained by the selected EIE run.
        scope_artifacts=artifacts
        scope_findings=findings
        directions={direction:sum(message["direction"]==direction for message in messages)
            for direction in ("SENT","RECEIVED","SYSTEM","UNKNOWN")}
        scope={"conversations":scope_conversations,"participants":scope_participants,"contacts":scope_contacts,
            "groups":scope_groups,"group_members":[item for item in group_members if item["group_id"] in {group["id"] for group in scope_groups}],
            "message_directions":directions,"attachments":scope_attachments,"messages":messages,
            "attachment_references":scope_references,
            "artifacts":scope_artifacts,"findings":scope_findings,"warnings":scope_warnings}
        partial=bool(conversation_id or config.get("start_local_date") or config.get("end_local_date"))
        return {"analysis":{"conversations":conversations,"participants":participants,"contacts":contacts,"groups":groups,
            "group_members":group_members,"message_directions":message_directions,"attachments":attachments,
            "attachment_references":attachment_references,"warnings":warnings},
            "scope":scope,"scope_info":{"is_partial":partial,"conversation_id":conversation_id,
                "conversation":next((item for item in conversations if item["id"]==conversation_id),None),
                "start_local_date":config.get("start_local_date"),"end_local_date":config.get("end_local_date")}}

    def _messages_for_scope(self, analysis_id, config):
        with closing(get_connection(self.db_path)) as connection:
            rows=[dict(row) for row in connection.execute("""SELECT m.id,m.analysis_id,m.conversation_id,m.participant_id,m.source_reference_id,
                m.line_start,m.line_end,m.original_timestamp,m.timestamp_local,m.timestamp_utc,m.timestamp_quality,m.direction,m.message_type,
                m.text_original,m.deleted_indicator,m.edited_indicator,m.call_indicator,p.name AS participant_name,c.title AS conversation_title,
                c.source_name AS conversation_source_name,s.source_name AS source_name_ref,s.source_sha256 FROM messages m
                LEFT JOIN participants p ON p.id=m.participant_id JOIN conversations c ON c.id=m.conversation_id
                LEFT JOIN source_references s ON s.id=m.source_reference_id WHERE m.analysis_id=?
                ORDER BY COALESCE(m.timestamp_local,m.original_timestamp,''),m.line_start,m.id""",(analysis_id,))]
        selected=[]
        for row in rows:
            if config.get("conversation_id") and row["conversation_id"]!=config["conversation_id"]: continue
            day=(row.get("timestamp_local") or "")[:10]
            if config.get("start_local_date") or config.get("end_local_date"):
                if not day or (config.get("start_local_date") and day<config["start_local_date"]) or (config.get("end_local_date") and day>config["end_local_date"]): continue
            selected.append(row)
        return selected

    @staticmethod
    def _selected_messages(selected, message_ids):
        message_ids=set(message_ids or ())
        allowed={message["id"]:message for message in selected["scope_data"]["messages"]}
        if not message_ids<=set(allowed): raise ValueError("Uno o más mensajes elegidos están fuera del alcance EIE.")
        return [allowed[key] for key in sorted(message_ids,key=lambda key:(allowed[key].get("source_name_ref") or "",allowed[key].get("line_start") or 0,key))]

    def _make_charts(self, selected, bundle, language):
        charts_dir=bundle/"assets"; charts_dir.mkdir()
        result={}
        logo_svg=ASSETS_DIR/"icons"/"elowen_logo.svg"
        if logo_svg.is_file():
            svg_out=charts_dir/"elowen_logo.svg"; shutil.copy2(logo_svg,svg_out); result["logo_svg"]=svg_out
            renderer=QSvgRenderer(str(logo_svg))
            if renderer.isValid():
                image=QImage(QSize(720,720),QImage.Format.Format_ARGB32_Premultiplied); image.fill(0)
                painter=QPainter(image); renderer.render(painter); painter.end()
                logo_png=charts_dir/"elowen_logo.png"; image.save(str(logo_png),"PNG"); result["logo_png"]=logo_png
        summary=selected["summary"]; network=summary.get("network",{}); timeline=summary.get("timeline",{})
        for item in selected.get("media_derived_artifacts",[]):
            filename=f"multimedia_{item['id']}.png"; path=charts_dir/filename
            path.write_bytes(item["payload"])
            item["report_path"]=path
            result[f"multimedia_{item['id']}"]=path
        def save_bar(key, labels, values, title, xlabel, color):
            if not labels: return
            order=list(range(len(labels)))
            fig,ax=plt.subplots(figsize=(8.0,max(3.0,min(8.0,0.36*len(labels)+1.3))))
            display_labels=["\n".join(textwrap.wrap(str(label),width=28,break_long_words=True,
                break_on_hyphens=False)) or "—" for label in labels]
            bars=ax.barh([display_labels[i] for i in reversed(order)],
                [values[i] for i in reversed(order)],color=color,height=.68)
            ax.set_title(title,fontsize=12,fontweight="bold",color="#24583d",pad=12)
            ax.set_xlabel(xlabel,color="#304b3a",labelpad=7)
            ax.tick_params(axis="both",labelsize=8.5,colors="#304b3a",pad=5)
            ax.grid(axis="x",alpha=.28,color="#78927f",linewidth=.75); ax.set_axisbelow(True)
            ax.margins(x=.16)
            ax.bar_label(bars,padding=4,fontsize=8,color="#304b3a")
            for spine in ("top","right"): ax.spines[spine].set_visible(False)
            for spine in ("left","bottom"): ax.spines[spine].set_color("#c9d8c4")
            fig.tight_layout(); path=charts_dir/f"{key}.png"; fig.savefig(path,dpi=145,facecolor="white"); plt.close(fig); result[key]=path
        participants=network.get("participant_metrics",[])
        save_bar("participant_messages",[str(row.get("label","")) for row in participants],
            [int(row.get("message_count",0)) for row in participants],_t(language,"messages_axis"),_t(language,"messages_axis"),"#34743b")
        conversations=network.get("conversation_metrics",[])
        save_bar("observed_connections",[str(row.get("label","")) for row in conversations],
            [int(row.get("observed_participant_count",0)) for row in conversations],_t(language,"connections_axis"),_t(language,"connections_axis"),"#75a380")
        days=timeline.get("local_day",{})
        if days:
            fig,ax=plt.subplots(figsize=(8.0,3.8)); labels=list(sorted(days)); positions=list(range(len(labels)))
            ax.bar(positions,[days[key] for key in labels],color="#75a380",width=.72)
            stride=max(1,(len(labels)+9)//10); visible_ticks=positions[::stride]
            ax.set_xticks(visible_ticks,[labels[position] for position in visible_ticks])
            ax.set_title(_t(language,"local_date"),fontsize=12,fontweight="bold",color="#24583d",pad=12)
            ax.set_xlabel(_t(language,"local_date"),color="#304b3a",labelpad=7)
            ax.set_ylabel(_t(language,"messages_axis"),color="#304b3a",labelpad=7)
            ax.tick_params(axis="both",labelsize=8.5,colors="#304b3a",pad=5)
            ax.tick_params(axis="x",rotation=35); ax.grid(axis="y",alpha=.28,color="#78927f",linewidth=.75); ax.set_axisbelow(True)
            ax.margins(x=.03)
            for spine in ("top","right"): ax.spines[spine].set_visible(False)
            for spine in ("left","bottom"): ax.spines[spine].set_color("#c9d8c4")
            fig.tight_layout()
            path=charts_dir/"timeline_local_day.png"; fig.savefig(path,dpi=145,facecolor="white"); plt.close(fig); result["timeline_local_day"]=path
        geo_result = selected.get("geospatial_result")
        geo_points = []
        seen_coordinates = set()
        for observation in tuple(getattr(geo_result, "observations", ()) or ()):
            latitude = getattr(observation, "latitude", None)
            longitude = getattr(observation, "longitude", None)
            if (isinstance(latitude, (int, float)) and isinstance(longitude, (int, float))
                    and -90 <= latitude <= 90 and -180 <= longitude <= 180):
                coordinate = (round(float(latitude), 8), round(float(longitude), 8))
                if coordinate not in seen_coordinates:
                    seen_coordinates.add(coordinate)
                    geo_points.append(coordinate)
        if geo_points:
            fig, ax = plt.subplots(figsize=(8.0, 5.0))
            latitudes, longitudes = zip(*geo_points)
            lon_span = max(longitudes) - min(longitudes)
            lat_span = max(latitudes) - min(latitudes)
            padding = max(3.0, min(35.0, max(lon_span, lat_span) * .18))
            bounds = (max(-180.0, min(longitudes) - padding),
                max(-90.0, min(latitudes) - padding),
                min(180.0, max(longitudes) + padding),
                min(90.0, max(latitudes) + padding))
            try:
                cartography = load_natural_earth()
            except (OSError, ValueError):
                cartography = None
            if cartography is not None:
                map_tolerance = max(.01, min(.2, max(lon_span, lat_span) / 1200))
                country_indexes = cartography.countries.query(bounds)
                for index in country_indexes:
                    feature = cartography.countries.features[index]
                    for part in feature.parts:
                        display_part = simplify_coordinates(part, map_tolerance)
                        if len(display_part) > 2:
                            ax.fill([point[0] for point in display_part], [point[1] for point in display_part],
                                facecolor="#e6eee2", edgecolor="#7d927e", linewidth=.35, zorder=1)
                    if 8 < max(lon_span, lat_span) < 180 and feature.name:
                        min_lon, min_lat, max_lon, max_lat = feature.bounds
                        if (max_lon - min_lon) > 12 and (max_lat - min_lat) > 6:
                            label = feature.name_es if language == "es" else feature.name
                            ax.text((min_lon + max_lon) / 2, (min_lat + max_lat) / 2,
                                label[:36], fontsize=6, color="#435b48", ha="center", zorder=2)
                if max(lon_span, lat_span) < 80:
                    for index in cartography.provinces.query(bounds)[:5000]:
                        feature = cartography.provinces.features[index]
                        for part in feature.parts:
                            display_part = simplify_coordinates(part, map_tolerance)
                            if len(display_part) > 1:
                                ax.plot([point[0] for point in display_part], [point[1] for point in display_part],
                                    color="#a3b09e", linewidth=.22, zorder=2)
                if max(lon_span, lat_span) < 35:
                    for place_count, index in enumerate(cartography.places.query(bounds)[:50]):
                        feature = cartography.places.features[index]
                        longitude, latitude = feature.parts[0][0]
                        ax.scatter([longitude], [latitude], s=4, c="#637969", zorder=2)
                        label = feature.name_es if language == "es" else feature.name
                        if label and place_count < 30:
                            ax.annotate(label[:30], (longitude, latitude), xytext=(2, 2),
                                textcoords="offset points", fontsize=5, color="#405a48", zorder=2)
            ax.scatter(longitudes, latitudes, s=58, c="#34743b", edgecolors="white", linewidths=1.0, zorder=3)
            for index, (longitude, latitude) in enumerate(zip(longitudes, latitudes), 1):
                ax.annotate(str(index), (longitude, latitude), xytext=(5, 5),
                    textcoords="offset points", fontsize=8, color="#203c30")
            footer = _t(language, "geo_context_attribution" if cartography is not None
                else "geo_context_fallback")
            ax.text(.01, .01, footer, transform=ax.transAxes, fontsize=7,
                color="#405a48", ha="left", va="bottom")
            ax.set_xlabel(_t(language, "longitude_axis"), color="#304b3a")
            ax.set_ylabel(_t(language, "latitude_axis"), color="#304b3a")
            ax.set_title(_t(language, "geo_schematic_title"), fontsize=12, fontweight="bold", color="#24583d", pad=12)
            ax.set_xlim(bounds[0], bounds[2]); ax.set_ylim(bounds[1], bounds[3])
            ax.grid(alpha=.3, color="#78927f", linewidth=.55, zorder=0)
            ax.tick_params(axis="both", labelsize=8.5, colors="#304b3a")
            for spine in ("top", "right"):
                ax.spines[spine].set_visible(False)
            for spine in ("left", "bottom"):
                ax.spines[spine].set_color("#c9d8c4")
            fig.tight_layout()
            path=charts_dir/"geospatial_schematic.png"
            fig.savefig(path,dpi=145,facecolor="white"); plt.close(fig)
            result["geospatial_schematic"] = path
        return result

    def _report_payload(self, selected, report_id, generated_at, audit, provenance, charts, conclusion, language, selected_messages):
        record,run,summary=selected["record"],selected["run"],selected["summary"]
        analysis_data,scope_data,scope=selected["analysis_data"],selected["scope_data"],selected["scope"]
        is_legacy=run["result_hash_version"]==V1
        lang=lambda key,**values:_t(language,key,**values)
        media_titles={"VIDEO_FRAME":"figure_video_frame","WAVEFORM":"figure_waveform",
            "SPECTROGRAM":"figure_spectrogram","IMAGE_HISTOGRAM":"figure_image_histogram"}
        section_titles=[lang(f"section_{i}") for i in range(10)]
        direction_titles={"SENT":lang("sent"),"RECEIVED":lang("received"),"SYSTEM":lang("system"),"UNKNOWN":lang("unknown")}
        conversation_titles={"INDIVIDUAL":lang("individual"),"GROUP":lang("group"),"UNKNOWN":lang("unknown")}
        case_rows=[(lang("case_number"),record["case_number"]),(lang("case_name"),record["name"]),(lang("case_status"),record["status"]),
            (lang("case_investigator"),record["investigator"]),(lang("analysis_date"),record["analysis_date"]),(lang("description"),record["description"]),
            (lang("generated_by"),selected.get("actor","—")),(lang("generated_at"),generated_at)]
        evidence_rows=[(lang("file_name"),record["filename"]),(lang("file_type"),record["evidence_file_type"]),
            (lang("case_evidence_type"),record["evidence_type"]),(lang("size_bytes"),record["size_bytes"]),
            (lang("evidence_id"),record["evidence_id"]),(lang("copy_id"),record["work_copy_id"]),
            (lang("parser"),f"{record['parser']} {record['parser_version']}"),(lang("analysis_id"),record["analysis_id"])]
        integrity_rows=[(lang("preserved_md5"),record["md5"]),(lang("preserved_sha1"),record["sha1"]),
            (lang("preserved_sha256"),record["evidence_sha256"]),(lang("copy_md5"),record["copy_md5"]),
            (lang("copy_sha1"),record["copy_sha1"]),(lang("copy_sha256"),record["copy_sha256"]),
            (lang("result_sha256"),run["result_sha256"]),(lang("hash_algorithm"),run["result_hash_version"]),
            (lang("integrity_status"),_display_code(language,record["integrity_status"])),(lang("provenance_check"),lang("verified") if provenance["verified"] else lang("not_verified"))]
        tools_used={lang("python_version"):sys.version.split()[0],lang("sqlite_version"):sqlite3.sqlite_version,
            lang("elowen_version"):APP_VERSION,lang("eie_version"):run["engine_version"],
            lang("reportlab_version"):package_version("reportlab"),lang("matplotlib_version"):matplotlib.__version__,
            lang("pillow_version"):package_version("pillow"),lang("parser_version"):f"{record['parser']} {record['parser_version']}"}
        tools_used[lang("version_scope_note")]=lang("version_scope_note_text")
        observed_tool_records=[]
        for media in selected["media_results"]:
            tools=media["metadata"].get("tools",{})
            if tools: observed_tool_records.append({"attachment":media["original_name"],"tools":tools})
        tools_used[lang("media_tools")]=observed_tool_records or lang("none_external")
        total=analysis_data; scope_info=scope
        scope_rows=[(lang("scope_full") if not scope["is_partial"] else lang("scope_partial"),""),
            (lang("scope_conversation"),scope["conversation"].get("title") if scope.get("conversation") else lang("scope_all_conversations")),
            (lang("scope_period"),f"{scope.get('start_local_date') or '—'} — {scope.get('end_local_date') or '—'}" if scope.get("start_local_date") or scope.get("end_local_date") else lang("scope_all_period")),
            (lang("warning_scope_note"),"")]
        totals=[(lang("total_conversations"),len(total["conversations"])),(lang("scope_conversations"),len(scope_data["conversations"])),
            (lang("total_participants"),len(total["participants"])),(lang("scope_participants"),len(scope_data["participants"])),
            (lang("total_contacts"),len(total["contacts"])),(lang("scope_contacts"),len(scope_data["contacts"])),
            (lang("total_groups"),len(total["groups"])),(lang("scope_groups"),len(scope_data["groups"])),
            (lang("total_messages"),sum(total["message_directions"].values())),(lang("scope_messages"),sum(scope_data["message_directions"].values())),
            (lang("total_attachments"),len(total["attachments"])),(lang("scope_attachments"),len(scope_data["attachments"])),
            (lang("total_attachment_references"),len({item["reference_id"] for item in total["attachment_references"]})),
            (lang("scope_attachment_references"),len({item["reference_id"] for item in scope_data["attachment_references"]})),
            (lang("physical_media_total"),summary.get("multimedia_inventory",{}).get("physical_multimedia_files_in_analysis",0)),
            (lang("physical_media_scope"),summary.get("multimedia_inventory",{}).get("physical_multimedia_files_in_scope",0)),
            (lang("media_processed"),summary.get("multimedia_inventory",{}).get("files_processed",0)),
            (lang("media_readable"),summary.get("multimedia_inventory",{}).get("files_readable",0)),
            (lang("media_missing_references"),summary.get("multimedia_inventory",{}).get("missing_references_in_scope",0)),
            (lang("media_omitted_count"),summary.get("multimedia_inventory",{}).get("omitted_markers_in_scope",0)),
            (lang("media_errors"),summary.get("multimedia_inventory",{}).get("analysis_errors",0)),
            (lang("total_parser_warnings"),len(total["warnings"])),(lang("scope_parser_warnings"),len(scope_data["warnings"])),
            (lang("scope_findings"),len(scope_data["findings"]))]
        warning_headers=[lang("warning_code"),lang("warning_message"),lang("line")+" · "+lang("source_reference")]
        warning_rows=lambda rows:[[row.get("code"),row.get("message"),
            f"{row.get('source_name') or row.get('source_reference_id') or '—'} · SHA-256 {row.get('source_sha256') or '—'} · L{row.get('line_start') or '—'}-{row.get('line_end') or '—'}"] for row in rows]
        def media_brief(item):
            metadata=item.get("metadata",{})
            values=[]
            for key in ("container","codec","duration_seconds","sample_rate_hz","channels","width","height"):
                if metadata.get(key) is not None:
                    values.append(f"{key}={metadata[key]}")
            for stream_key in ("video","audio"):
                stream=metadata.get(stream_key) or {}
                if stream.get("codec") and stream.get("codec") not in [part.split("=",1)[1] for part in values if part.startswith("codec=")]:
                    values.append(f"{stream_key}_codec={stream['codec']}")
                if stream.get("width") and not metadata.get("width"):
                    values.append(f"width={stream['width']}")
                if stream.get("height") and not metadata.get("height"):
                    values.append(f"height={stream['height']}")
            refs=metadata.get("message_references") or []
            if refs: values.append(f"message_references={len(refs)}")
            values.append(lang("media_metadata_in_annex"))
            return " · ".join(values)
        scoped_warning_rows=(warning_rows(scope_data["warnings"]) or
            [[lang("no_scoped_warnings"),lang("warning_scope_note"),"—"]])
        results_tables={
            lang("conversations"):[[lang("conversation"),lang("kind"),lang("message_count"),lang("source_reference")]]+
                [[row["title"],conversation_titles.get(row["conversation_type"],row["conversation_type"]),f"{row['message_count']} · {row['participant_count']} {lang('participants').lower()}",row["source_name"]] for row in scope_data["conversations"]],
            lang("participants"):[[lang("name"),lang("conversation"),lang("message_count"),lang("first_activity")+" — "+lang("last_activity")]]+
                [[f"{row['name']} · {row['phone'] or '—'}",row["conversation_title"],row["message_count"],f"{row['first_activity'] or '—'} — {row['last_activity'] or '—'}"] for row in scope_data["participants"]],
            lang("contacts"):[[lang("name"),lang("contact_kind"),lang("basis"),lang("source_reference")]]+
                [[f"{row['participant_name']} · {row['phone'] or '—'}",_display_code(language,row["contact_kind"]),_display_code(language,row["identification_basis"]),row["source_name"]] for row in scope_data["contacts"]],
            lang("groups"):[[lang("name"),lang("conversation"),lang("members"),lang("membership")]]+
                [[row["name"],row["conversation_title"],"; ".join(m["name"] for m in scope_data["group_members"] if m["group_id"]==row["id"]),_display_code(language,row["membership_completeness"])] for row in scope_data["groups"]],
            lang("messages_by_direction"):[[lang("direction"),lang("count")]]+
                [[direction_titles[key],scope_data["message_directions"][key]] for key in ("SENT","RECEIVED","SYSTEM","UNKNOWN")],
            lang("attachments"):[[lang("attachment_name")+" · "+lang("media_type"),lang("size_bytes")+" · "+lang("availability"),lang("sha256"),lang("source_location")]]+
                [[f"{row['original_name']} · {row['media_type']}",f"{row['size_bytes']} · {_display_code(language,row['availability'])}",row["sha256"],f"{row['source_name'] or '—'}:{row['line_start'] or '—'}-{row['line_end'] or '—'}"] for row in scope_data["attachments"]],
            lang("attachment_references"):[[lang("referenced_name"),lang("association_status"),lang("candidate_count"),lang("physical_member"),lang("source_location")]]+
                ([[row["referenced_name"],_display_code(language,row["match_status"]),row["candidate_count"],
                  row["physical_member_name"] or "—",
                  f"{row['source_name'] or '—'} · SHA-256 {row['source_sha256'] or '—'} · L{row['line_start']}-{row['line_end']}"]
                  for row in scope_data["attachment_references"]] or
                 [[lang("no_attachment_references"),"—","—","—","—"]]),
            lang("artifacts"):[[lang("artifact_type")+" · "+lang("rule"),lang("original_value"),lang("normalized_value")+" · "+lang("validation"),lang("source_location")+" · "+lang("limitations")]]+
                [[f"{row['artifact_type']} · {row['rule_id']} {row['rule_version']}",row["value_original"],f"{row['value_normalized'] or '—'} · {row['validation_status']}",
                  f"{row.get('source_name') or row.get('source_reference_id') or '—'} · SHA-256 {row.get('source_sha256') or '—'} · msg {row.get('message_id') or '—'} · L{row.get('line_start') or '—'}-{row.get('line_end') or '—'} · {row['limitations']}"] for row in scope_data["artifacts"]],
            lang("timeline"):[[lang("bucket"),lang("count")]]+[[day,count] for day,count in sorted(summary.get("timeline",{}).get("local_day",{}).items())],
            lang("warnings_global"):[warning_headers,*warning_rows(total["warnings"])],
            lang("eie_multimedia_results"):[[lang("attachment_name"),lang("kind"),lang("engine_status"),lang("original_value")]]+
                [[item["original_name"],item["format_detected"],_display_code(language,item["status"]),
                  media_brief(item)]
                 for item in selected["media_results"]]
        }
        documents = selected.get("document_results", {})
        document_result_rows=[[lang("attachment_name"),lang("document_format"),
            lang("engine_status"),lang("extraction_summary")]]
        document_result_rows.extend(
            [[next((row["original_name"] for row in scope_data["attachments"]
                    if str(row["id"]) == str(item["attachment_id"])), item["attachment_id"]),
              item["detected_format"],
              (_display_code(language,item["status"]) if item["provenance_valid"]
                  else lang("provenance_mismatch")),
              f"{lang('extracted_sections_count',count=len(item['text_sections']))}; "
              f"{lang('extracted_tables_count',count=len(item['tables']))}"]
             for item in documents.get("records", [])])
        results_tables[lang("document_results")]=document_result_rows
        geo_result = selected.get("geospatial_result")
        geo_observations = tuple(geo_result.observations) if geo_result else ()
        distinct_geo_coordinates = {
            (round(float(item.latitude), 8), round(float(item.longitude), 8))
            for item in geo_observations
            if isinstance(item.latitude, (int, float)) and isinstance(item.longitude, (int, float))
            and -90 <= item.latitude <= 90 and -180 <= item.longitude <= 180
        }
        distinct_geo_messages = {str(item.message_id) for item in geo_observations
            if getattr(item, "message_id", None) is not None}
        geospatial_result_rows=[[lang("observation_id"),lang("location_type"),
            lang("location_status"),lang("coordinates"),lang("source_reference"),lang("sha256")]]
        geospatial_result_rows.extend(
            [[item.observation_id,_display_code(language,item.observation_type),
              _display_code(language,item.location_status),
              (f"{item.latitude:.6f}, {item.longitude:.6f}" if item.latitude is not None else lang("no_coordinates")),
              f"{item.source_name or item.source_reference_id or item.attachment_id or '—'} · L{item.line_start or '—'}-{item.line_end or '—'}",
              item.source_sha256 or item.attachment_sha256 or "—"]
             for item in geo_observations])
        results_tables[lang("geospatial_results")]=geospatial_result_rows
        results_tables[lang("document_result_count")]=[[lang("document_result_count"),len(documents.get("records",[]))],
            [lang("document_history_count"),documents.get("history_count",0)],
            [lang("scope_attachment_count"),documents.get("scope_attachment_count",0)]]
        results_tables[lang("geospatial_summary")]=[[lang("geospatial_summary"),len(geo_observations)],
            [lang("source_sha256"),geo_result.source_sha256 if geo_result else lang("not_available")],
            [lang("result_sha256"),geo_result.intelligence_result_sha256 if geo_result else lang("not_available")],
            [lang("limitations")," · ".join(geo_result.warnings) if geo_result and geo_result.warnings else lang("none_recorded")],
            [lang("resource_limits"),", ".join(geo_result.limits_applied) if geo_result and geo_result.limits_applied else lang("none_recorded")]]
        valid_scope_timestamps = 0
        for message in scope_data["messages"]:
            local_timestamp = message.get("timestamp_local")
            quality = str(message.get("timestamp_quality") or "")
            if not local_timestamp or "AMBIGUOUS" in quality or "INVALID" in quality:
                continue
            try:
                datetime.fromisoformat(local_timestamp)
            except (TypeError, ValueError):
                continue
            valid_scope_timestamps += 1
        timeline_summary = {"valid_local_timestamp_count":valid_scope_timestamps,
            "excluded_or_ambiguous_timestamp_count":len(scope_data["messages"])-valid_scope_timestamps,
            "warning":summary.get("timeline",{}).get("warning")}
        results_tables[lang("quantitative_summary")]=[
            [lang("scope_messages"),sum(scope_data["message_directions"].values())],
            [lang("scope_participants"),len(scope_data["participants"])],
            [lang("scope_groups"),len(scope_data["groups"])],
            [lang("scope_conversations"),len(scope_data["conversations"])],
            [lang("scope_attachments"),len(scope_data["attachments"])],
            [lang("document_result_count"),len(documents.get("records",[]))],
            [lang("geospatial_results"),len(geo_observations)],
            [lang("distinct_coordinates"),len(distinct_geo_coordinates)],
            [lang("distinct_source_messages"),len(distinct_geo_messages)]]
        temporal_config = selected.get("eie_config", {})
        parser_config = selected.get("record", {}).get("analysis_config", {})
        owner_id=parser_config.get("owner")
        owner_label=(next((person.get("name") for person in analysis_data.get("participants", [])
            if str(person.get("id"))==str(owner_id)),None) if owner_id is not None else None)
        results_tables[lang("temporal_basis")]=[
            [lang("date_format"),parser_config.get("date_format") or temporal_config.get("date_format") or lang("not_recorded")],
            [lang("timezone"),parser_config.get("timezone") or temporal_config.get("timezone") or lang("no_timezone_assigned")],
            [lang("analysis_owner"),(f"{owner_label} · {owner_id}" if owner_label else
                (lang("owner_not_resolved") if owner_id is not None else lang("owner_not_selected")))],
            [lang("scope_period"),f"{scope.get('start_local_date') or lang('not_selected')} — {scope.get('end_local_date') or lang('not_selected')}" if scope.get("start_local_date") or scope.get("end_local_date") else lang("all_recorded_period")],
            [lang("temporal_valid_count"),timeline_summary.get("valid_local_timestamp_count",0)],
            [lang("temporal_excluded_count"),timeline_summary.get("excluded_or_ambiguous_timestamp_count",0)],
            [lang("temporal_exclusion_reason"),lang("temporal_exclusion_note")]]
        document_cards=[]
        for item in documents.get("records", []):
            attachment_name=next((row["original_name"] for row in scope_data["attachments"]
                if str(row["id"]) == str(item["attachment_id"])), str(item["attachment_id"]))
            status=(_display_code(language,item["status"]) if item["provenance_valid"]
                else lang("provenance_mismatch"))
            if item["provenance_valid"]:
                detail_rows=[
                    [lang("document_format"),item["detected_format"]],
                    [lang("engine_status"),status],
                    [lang("source_sha256"),item["source_sha256"]],
                    [lang("document_extractor"),item["analyzer_version"]],
                    [lang("text_sections_label"),len(item.get("text_sections",[]))],
                    [lang("tables_label"),len(item.get("tables",[]))],
                    [lang("metadata"),_document_metadata_labels(language,item.get("metadata",{})) or lang("none_recorded")],
                    [lang("warnings"),item.get("warnings",[]) or lang("no_warnings")],
                    [lang("limitations"),item.get("limitations",[]) or lang("none_recorded")],
                    [lang("document_text_omitted"),""]]
            else:
                detail_rows=[[lang("engine_status"),status],
                    [lang("limitations"),lang("document_details_omitted_provenance")]]
            document_cards.append({"attachment_name":attachment_name,"rows":detail_rows})
        if scope["is_partial"]:
            results_tables[lang("warnings_scope")]=[warning_headers,*scoped_warning_rows]
        message_table=([[lang("message_id"),lang("timestamp_original")+" · "+lang("direction")+" · "+lang("name"),lang("source_reference")+" · "+lang("line"),lang("original_text")]]+
            [[message["id"],f"{message['original_timestamp'] or message['timestamp_local'] or '—'} · {direction_titles.get(message['direction'],message['direction'])} · {message['participant_name'] or '—'}",
              f"{message.get('source_name_ref') or '—'} · SHA-256 {message.get('source_sha256') or '—'} · L{message['line_start']}-{message['line_end']}",message["text_original"]]
             for message in selected_messages])
        figure_meta=[]
        for key,title_key,description_key in (("participant_messages","figure_network_messages","figure_desc_messages"),
            ("observed_connections","figure_network_degree","figure_desc_degree"),("timeline_local_day","figure_timeline","figure_desc_timeline")):
            if key in charts: figure_meta.append({"key":key,"title":lang(title_key,n=len(figure_meta)+1),"description":lang(description_key),"path":charts[key]})
        for item in selected.get("media_derived_artifacts",[]):
            title_key=media_titles.get(item["artifact_type"])
            if title_key:
                figure_meta.append({"key":f"multimedia_{item['id']}",
                    "title":lang(title_key,n=len(figure_meta)+1,attachment=item["original_name"]),
                    "description":lang(title_key+"_description",attachment=item["original_name"],
                        source_sha256=item["media_sha256"],timestamp=item["timestamp_seconds"]),
                    "path":item["report_path"]})
        if "geospatial_schematic" in charts:
            figure_meta.append({"key":"geospatial_schematic",
                "title":lang("figure_geo_schematic_title",n=len(figure_meta)+1),
                "description":lang("geo_schematic_description"),
                "path":charts["geospatial_schematic"]})
        is_partial=scope["is_partial"]
        findings_rows=[]
        for finding in selected["scope_data"]["findings"]:
            source_labels=[]
            for source in finding["sources"]:
                source_labels.append(f"{source.get('source_name') or source.get('source_reference_id') or '—'} · SHA-256 {source.get('source_sha256') or '—'} · L{source.get('line_start') or '—'}-{source.get('line_end') or '—'} · msg {source.get('message_id') or '—'}")
            findings_rows.append({"id":finding["id"],"rule_id":finding["rule_id"],"rule_version":finding["rule_version"],
                "status":_display_status(language,finding["review_status"]),"status_code":finding["review_status"],"relevance":finding["relevance"],
                "title":finding["title"],"description":finding["description"],"methodology":finding["methodology"],
                "limitations":finding["limitations"],"observations":finding["observations"],"origin":finding["origin"],
                "sources":source_labels,"evidence_ids":finding["evidence_ids"]})
        # These are fixed EIE-generated methodology notes. Translate only these
        # exact known strings in the presentation; the canonical summary retained
        # in annexes remains byte-for-byte/value-for-value unchanged.
        limitations=_display_methodological_limitations(language, summary.get("limitations",[]))
        narrative=lang("methodology_narrative")
        automatic_summary=lang("automatic_summary_text",
            messages=_counted_label(language,"count_message",sum(scope_data["message_directions"].values())),
            participants=_counted_label(language,"count_participant",len(scope_data["participants"])),
            conversations=_counted_label(language,"count_conversation",len(scope_data["conversations"])),
            attachments=_counted_label(language,"count_attachment",len(scope_data["attachments"])),
            findings=_counted_label(language,"count_finding",len(findings_rows)),
            documents=_counted_label(language,"count_document_result",len(documents.get("records",[]))),
            locations=_counted_label(language,"count_geospatial_observation",len(geo_observations)))
        manual_interpretation=conclusion.strip() or lang("no_conclusion")
        if is_legacy: repro=lang("v1_notice")
        else: repro=lang("v2_notice")
        sections=[
            {"title":section_titles[0],"rows":case_rows},
            {"title":section_titles[1],"rows":evidence_rows},
            {"title":section_titles[2],"rows":integrity_rows},
            {"title":section_titles[3],"rows":[(lang("methodology_procedure"),narrative),(lang("reproducibility"),repro)]},
            {"title":section_titles[4],"rows":list(tools_used.items())},
            {"title":section_titles[5],"rows":[(lang("results_total"),""),(lang("results_scope"),"")],"scope_rows":scope_rows,"totals":totals,"tables":results_tables,"document_cards":document_cards,"selected_messages":message_table},
            {"title":section_titles[6],"findings":findings_rows},
            {"title":section_titles[7],"figures":figure_meta},
            {"title":section_titles[8],"rows":[(lang("automatic_summary"),automatic_summary),
                (lang("investigator_interpretation"),manual_interpretation),
                (lang("scope_caution")," ".join(limitations) if limitations else lang("scope_caution"))],
                "manual_interpretation":manual_interpretation},
            {"title":section_titles[9],"rows":[(lang("source_references"),len(selected["source_references"])),(lang("export_derivatives"),sum(1 for figure in figure_meta if not figure["key"].startswith("multimedia_"))),(lang("audit_head"),audit["head_hash"]),(lang("audit_event"),"REPORT_GENERATED"),(lang("hash_scope_note"),lang("hash_scope_note")),(lang("multimedia_extension_note"),lang("multimedia_extension_note"))],
             "annex_files":[lang("annexes_file"),lang("manifest_file"),lang("integrity_file"),lang("figures_index")]}]
        record={**record,"case_id":record["id"]}
        scope_annex={key:value for key,value in scope_data.items() if key!="messages"}
        scope_annex["message_count"]=len(scope_data["messages"])
        document_annex=[]
        document_budget=8*1024*1024
        for item in selected.get("document_results",{}).get("records",[]):
            exported={key:value for key,value in item.items()}
            if not item.get("provenance_valid"):
                exported={key:item[key] for key in ("id","case_id","evidence_id","work_copy_id",
                    "analysis_id","attachment_id","source_sha256","detected_format","status",
                    "analyzer_version","created_at_utc","provenance_valid")}
                exported["details_omitted_provenance_mismatch"]=True
                document_annex.append(exported)
                continue
            exported["text_sections_count"] = len(item.get("text_sections", []))
            exported["tables_count"] = len(item.get("tables", []))
            exported["text_sections"] = []
            exported["tables"] = []
            exported["content_omitted_without_explicit_selection"] = True
            candidate=_canonical(exported)
            if len(candidate)>document_budget:
                exported["text_sections"]=[]; exported["tables"]=[]
                exported["metadata"]={}
                exported["warnings"]=[]
                exported["details_omitted_resource_limit"]=True
                candidate=_canonical(exported)
            if len(candidate)>document_budget:
                exported={key:item[key] for key in ("id","case_id","evidence_id","work_copy_id",
                    "analysis_id","attachment_id","source_sha256","detected_format","status",
                    "analyzer_version","created_at_utc","provenance_valid")}
                exported["details_omitted_resource_limit"]=True
                candidate=_canonical(exported)
            document_budget=max(0,document_budget-len(candidate))
            document_annex.append(exported)
        geospatial_annex=[]
        for item in geo_observations:
            observation=asdict(item)
            observation.pop("message_text",None)
            geospatial_annex.append(observation)
        findings_annex=[]
        for finding in selected["findings"]:
            findings_annex.append({**finding,"sources":[{key:value for key,value in source.items() if key!="text_original"}
                for source in finding["sources"]]})
        export_derivatives=[]
        for key,chart_path in sorted(charts.items()):
            if key in {"logo_svg","logo_png"} or key.startswith("multimedia_"):
                continue
            export_derivatives.append({"file":chart_path.relative_to(chart_path.parents[1]).as_posix(),
                "sha256":_sha256(chart_path),"kind":key,
                "source_result_sha256":(geo_result.intelligence_result_sha256
                    if key=="geospatial_schematic" and geo_result else run["result_sha256"]),
                "method":lang("export_figure_method"),
                "limitations":(lang("geo_schematic_description") if key=="geospatial_schematic"
                    else lang("export_figure_derivative_note"))})
        presentation_summary={
            "message_count":sum(scope_data["message_directions"].values()),
            "participant_record_count":len(scope_data["participants"]),
            "conversation_count":len(scope_data["conversations"]),
            "group_count":len(scope_data["groups"]),
            "physical_attachment_count":len(scope_data["attachments"]),
            "document_result_count":len(documents.get("records",[])),
            "geospatial_observation_count":len(geo_observations),
            "distinct_coordinate_count":len(distinct_geo_coordinates),
            "distinct_source_message_count":len(distinct_geo_messages)}
        annexes={"format":"elowen-report-annexes-v2","report_id":report_id,"language":language,
            "selected_ids":{"case_id":record["case_id"],"evidence_id":record["evidence_id"],"analysis_id":record["analysis_id"],"work_copy_id":record["work_copy_id"],"intelligence_run_id":run["id"]},
            "evidence_identity":{"evidence_id":record["evidence_id"],"stored_filename":record["filename"],"size_bytes":record["size_bytes"],"imported_at":record["imported_at"],"imported_by":record["imported_by"],"integrity_status":record["integrity_status"]},
            "evidence_hashes":{"md5":record["md5"],"sha1":record["sha1"],"sha256":record["evidence_sha256"]},
            "working_copy_identity":{"work_copy_id":record["work_copy_id"],"created_at":record["copy_created"],"created_by":record["copy_operator"]},
            "working_copy_hashes":{"md5":record["copy_md5"],"sha1":record["copy_sha1"],"sha256":record["copy_sha256"]},
            "analytical_result":{"sha256":run["result_sha256"],"algorithm":run["result_hash_version"],"engine_version":run["engine_version"],"config_sha256":run["config_sha256"],"started_at_utc":run["started_at_utc"],"completed_at_utc":run["completed_at_utc"]},
            "full_parser_configuration":record["analysis_config"],"full_eie_configuration":selected["eie_config"],
            "report_presentation":{"automatic_summary_counts":presentation_summary,
                "manual_interpretation":conclusion.strip() or None,
                "temporal_interpretation":{"date_format":parser_config.get("date_format"),
                    "timezone":parser_config.get("timezone"),"analysis_owner_id":owner_id,
                    "analysis_owner_label":owner_label,"selected_period_start":scope.get("start_local_date"),
                    "selected_period_end":scope.get("end_local_date"),
                    "valid_local_timestamp_count":timeline_summary.get("valid_local_timestamp_count",0),
                    "excluded_or_ambiguous_timestamp_count":timeline_summary.get("excluded_or_ambiguous_timestamp_count",0),
                    "exclusion_rule_code":"AMBIGUOUS_OR_INVALID_SOURCE_TIMESTAMP",
                    "recorded_exclusion_note":timeline_summary.get("warning")}},
            "complete_analysis_tables":analysis_data,"selected_eie_scope":{"scope":scope,"tables":scope_annex,"summary":summary},
            "source_references":selected["source_references"],"provenance_check":provenance,"audit_chain_snapshot":{"algorithm":"SHA-256 chained audit events","head_hash":audit["head_hash"],"event_count":audit["events_checked"],"valid":audit["valid"]},
            "findings":findings_annex,"artifacts":selected["artifacts"],"parser_warnings":selected["warnings"],
            "selected_messages":selected_messages,"eie_multimedia_results":selected["media_results"],
            "document_analysis_results":{"scope_attachment_count":documents.get("scope_attachment_count",0),
                "history_count":documents.get("history_count",0),"latest_results":document_annex,
                "detail_limit_bytes":8*1024*1024},
            "geospatial_analysis":{"case_id":geo_result.case_id if geo_result else None,
                "evidence_id":geo_result.evidence_id if geo_result else None,
                "work_copy_id":geo_result.work_copy_id if geo_result else None,
                "analysis_id":geo_result.analysis_id if geo_result else None,
                "intelligence_run_id":geo_result.intelligence_run_id if geo_result else None,
                "source_sha256":geo_result.source_sha256 if geo_result else None,
                "intelligence_result_sha256":geo_result.intelligence_result_sha256 if geo_result else None,
                "limits_applied":geo_result.limits_applied if geo_result else (),
                "warnings":geo_result.warnings if geo_result else (),"observations":geospatial_annex},
            "export_derivatives":export_derivatives,
            "multimedia_derived_artifacts":[{key:item[key] for key in ("id","attachment_id","original_name","artifact_type",
                "sequence","timestamp_seconds","media_sha256","payload_sha256","mime_type","metadata")}
                for item in selected.get("media_derived_artifacts",[])],
            "multimedia_artifact_selection":selected.get("multimedia_artifact_selection",{}),
            "multimedia_extension_points":{"photographs":["IMAGE_HISTOGRAM"],"advanced_metadata":["EXIF","GPS","XMP","IPTC"],
                "video_frames":["VIDEO_FRAME"],"waveforms":["WAVEFORM"],"spectrograms":["SPECTROGRAM"],
                "multimedia_findings":["PERCEPTUAL_IMAGE_MATCH_CANDIDATE"]},
            "reproducibility":{"reference_scope":"Stable SHA-256 derived from selected EIE SHA-256, algorithm version and report schema; not the hash of the full rendered document.","export_hash_scope":"Generated file bytes including generation IDs, dates and document metadata.","legacy_v1":"Recorded V1 hash preserved as-is; not recalculated or asserted as V2." if is_legacy else None}}
        return {"id":report_id,"generated_at":generated_at,"language":language,"brand":APP_SUBTITLE,"slogan":APP_SLOGAN,
            "record":record,"run":run,"summary":summary,"sections":sections,"annexes":annexes,"charts":charts,
            "figures":figure_meta,"legacy":is_legacy,"findings":findings_rows,"selected_messages":selected_messages}

    @staticmethod
    def _value_text(value):
        if value is None: return "—"
        if isinstance(value, dict):
            if not value: return "—"
            return "\n".join(
                f"{str(key).replace('_', ' ').strip().capitalize()}: {ReportEngine._value_text(value[key])}"
                for key in sorted(value, key=str)
            )
        if isinstance(value, list):
            if not value: return "—"
            return "\n".join(f"• {ReportEngine._value_text(item)}" for item in value)
        return str(value)

    @classmethod
    def _html_value(cls, value, depth=0):
        if depth >= 8:
            return "<div class='cell-value'>" + _safe(cls._value_text(value)).replace("\n", "<br>") + "</div>"
        if isinstance(value, dict):
            if not value: return "—"
            items = ["<div class='detail-item'><dt>" + _safe(str(key).replace("_", " ").strip().capitalize())
                + "</dt><dd>" + cls._html_value(value[key], depth + 1) + "</dd></div>"
                for key in sorted(value, key=str)]
            return "<dl class='detail-list'>" + "".join(items) + "</dl>"
        if isinstance(value, list):
            if not value: return "—"
            return "<ul class='cell-list'>" + "".join(
                "<li>" + cls._html_value(item, depth + 1) + "</li>" for item in value
            ) + "</ul>"
        return _safe(cls._value_text(value))

    def _html_table(self, rows, *, header=True, empty_text="No results recorded"):
        if not rows: return "<p class='empty-state'>"+_safe(empty_text)+"</p>"
        head=rows[0]; body=rows[1:] if header else rows
        if header and not body:
            return "<p class='empty-state'>"+_safe(empty_text)+"</p>"
        result=["<div class='table-wrap'><table>"]
        if header:
            result.append("<thead><tr>")
            result.extend(f"<th>{_safe(value)}</th>" for value in head)
            result.append("</tr></thead><tbody>")
        else:
            result.append("<tbody>")
        for row in body:
            result.append("<tr>"+"".join(f"<td>{self._html_value(value)}</td>" for value in row)+"</tr>")
        result.append("</tbody></table></div>")
        return "".join(result)

    def _render_html(self, payload):
        language=payload["language"]; t=lambda key,**values:_t(language,key,**values)
        parts=[f"<!doctype html><html lang='{language}'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>{_safe(t('cover'))} — Elowen</title>",
            "<style>@page{size:A4;margin:18mm 16mm 20mm;@top-center{content:'Elowen · WhatsApp Forensic Intelligence';color:#567360;font-size:9pt}@bottom-right{content:counter(page);color:#567360;font-size:9pt}}*{box-sizing:border-box}body{font:10.5pt/1.48 'Segoe UI',Arial,sans-serif;color:#203c30;margin:0}h1,h2,h3{color:#24583d;line-height:1.2}h1{font-size:25pt}h2{font-size:17pt;border-bottom:2px solid #b8d3b1;padding-bottom:5pt;margin:22pt 0 10pt;break-after:avoid}h3{font-size:12pt;break-after:avoid}.cover{height:250mm;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;border:1px solid #d4e2d0;background:linear-gradient(160deg,#f7f9f5,#e5ede2)}.cover img{width:42mm;height:42mm;object-fit:contain}.cover .slogan{font-style:italic;color:#60796a}.cover .meta{margin-top:20mm;text-align:left;display:inline-block}.toc{page-break-after:always}.toc a{color:#24583d;text-decoration:none}.section{break-before:page}.section:first-of-type{break-before:auto}.table-wrap{overflow:visible;margin:8pt 0 16pt}table{width:100%;border-collapse:collapse;font-size:8.5pt;table-layout:fixed;break-inside:auto}thead{display:table-header-group}tr{break-inside:avoid}th{background:#24583d;color:white;text-align:left}th,td{padding:5pt;border:1px solid #c9d8c4;vertical-align:top;overflow-wrap:anywhere}td pre{white-space:pre-wrap;word-break:break-word;font:inherit;margin:0}.figure{break-inside:avoid;margin:18pt 0}.figure img{width:100%;max-height:125mm;object-fit:contain}.figure figcaption{font-weight:600;color:#24583d}.figure p{margin:3pt 0;color:#566b5d}.warning{border-left:4px solid #bb7b16;background:#fff3d6;padding:10pt}.finding{border:1px solid #d4e2d0;border-left:4px solid #34743b;padding:9pt;margin:10pt 0;break-inside:avoid}.finding.rejected{border-left-color:#8b4a46}.hash{font:8pt Consolas,monospace;overflow-wrap:anywhere}.small{font-size:8pt;color:#60796a}.running-header{border-bottom:1px solid #d4e2d0;padding:8pt 0;color:#567360}.conclusion{background:#f1f6ef;padding:12pt;border-radius:4pt}@media print{.cover{break-after:page}.section{break-before:page}.toc{break-after:page}a{color:inherit}.table-wrap{overflow:visible}}</style></head><body>",
            f"<header class='cover'><img src='assets/elowen_logo.svg' alt='Elowen'><h1>{_safe(t('cover'))}</h1><p>{_safe(t('brand'))}</p><p class='slogan'>{_safe(payload['slogan'])}</p><div class='meta'><p><b>{_safe(t('case_number'))}:</b> {_safe(payload['record']['case_number'])}</p><p><b>{_safe(t('evidence_id'))}:</b> {_safe(payload['record']['evidence_id'])}</p><p><b>{_safe(t('result_sha256'))}:</b> <span class='hash'>{_safe(payload['run']['result_sha256'])}</span></p><p><b>{_safe(t('generated_at'))}:</b> {_safe(payload['generated_at'])}</p></div></header>",
            f"<nav class='toc'><h2>{_safe(t('contents'))}</h2><ol>"]
        parts[1] = parts[1].replace(
            "@top-center{content:'Elowen \u00b7 WhatsApp Forensic Intelligence';",
            f"@top-center{{content:'{_safe(t('brand'))}';",
            1,
        )
        parts[1] = parts[1].replace("@bottom-right{content:counter(page);",
            f"@bottom-right{{content:'{_safe(t('page'))} ' counter(page) ' {t('page_of')} ' counter(pages);", 1)
        parts[1]=parts[1].replace("</style></head><body>",
            ".cover{height:auto;min-height:220mm;padding:18mm 16mm;background:linear-gradient(155deg,#f8faf6,#e6eee3)}"
            ".cover .meta{max-width:100%;padding:10pt 16pt;border:1px solid #c6d8c0;background:#fff;border-radius:5pt}"
            ".section{break-before:auto}.section h2{break-after:avoid}"
            "th,td{padding:6pt 7pt}tbody tr:nth-child(even){background:#f4f7f2}"
            ".toc{padding:8pt 14pt;border-left:3px solid #75a380;background:#f5f8f3}"
            ".detail-list{margin:0}.detail-item{display:grid;grid-template-columns:minmax(7em,30%) 1fr;gap:.5em;padding:.15em 0}"
            ".detail-item dt{font-weight:600;color:#294a35}.detail-item dd{margin:0;min-width:0;overflow-wrap:anywhere}"
            ".cell-list{margin:0;padding-left:16pt}.cell-list li{margin:0 0 3pt}.table-wrap td{line-height:1.4}"
            ".hash{overflow-wrap:anywhere;word-break:break-all}.figure summary{cursor:pointer;color:#24583d}.figure details img{max-height:none}"
            "a:focus,summary:focus{outline:3px solid #316c44;outline-offset:2px}"
            ".table-wrap{max-width:100%;overflow-x:auto;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}"
            ".document-card{border:1px solid #d4e2d0;border-left:3px solid #75a380;border-radius:4pt;padding:8pt 10pt;margin:9pt 0}"
            ".document-card h4{color:#294a35;margin:0 0 4pt;font-size:10.5pt}"
            "@media(max-width:700px){.detail-item{grid-template-columns:1fr;gap:.15em}.table-wrap table{min-width:620px}}"
            "@media print{.cover{min-height:220mm;break-after:page}.section{break-before:auto}.toc{break-after:page}.table-wrap{overflow:visible}}"
            "</style></head><body>",1)
        for index,section in enumerate(payload["sections"]): parts.append(f"<li><a href='#section-{index}'>{index+1:02d}. {_safe(section['title'])}</a></li>")
        parts.append("</ol></nav>")
        if payload["legacy"]: parts.append(f"<aside class='warning'>{_safe(t('v1_notice'))}</aside>")
        for index,section in enumerate(payload["sections"]):
            parts.append(f"<section class='section' id='section-{index}'><h2>{index+1:02d}. {_safe(section['title'])}</h2>")
            if index in (0,1,2,3,4,9):
                parts.append(self._html_table([[t("kind"),t("original_value")],*section["rows"]],empty_text=t("no_results")))
            if index==5:
                parts.append(f"<h3>{_safe(t('results_total'))}</h3>"+self._html_table([[t("kind"),t("count")],*section["totals"]],empty_text=t("no_results")))
                parts.append(f"<h3>{_safe(t('results_scope'))}</h3>"+self._html_table([[t("kind"),t("original_value")],*section["scope_rows"]],empty_text=t("no_results")))
                for title,rows in section["tables"].items():
                    if title==t("document_results"):
                        empty=t("no_document_results")
                    elif title==t("geospatial_results"):
                        empty=t("no_geospatial_results")
                    else:
                        empty=t("no_results")
                    parts.append(f"<h3>{_safe(title)}</h3>"+self._html_table(rows,empty_text=empty))
                parts.append(f"<h3>{_safe(t('document_details'))}</h3>")
                if not section.get("document_cards"):
                    parts.append("<p class='empty-state'>"+_safe(t("no_document_results"))+"</p>")
                for card in section.get("document_cards",[]):
                    card_rows=[[t("kind"),t("original_value")],*card["rows"]]
                    parts.append("<article class='document-card'><h4>"+_safe(card["attachment_name"])+"</h4>"
                        +self._html_table(card_rows,empty_text=t("no_document_results"))+"</article>")
                if len(section["selected_messages"])>1: parts.append(f"<h3>{_safe(t('selected_messages'))}</h3>"+self._html_table(section["selected_messages"],empty_text=t("no_results")))
            elif index==6:
                if not section["findings"]: parts.append("<p>"+_safe(t('no_findings'))+"</p>")
                for finding in section["findings"]:
                    rows=[[t("finding_id"),finding["id"]],[t("rule"),f"{finding['rule_id']} · {finding['rule_version']}"],
                        [t("review_status"),finding["status"]],[t("relevance"),finding["relevance"]],[t("title"),finding["title"]],
                        [t("description_finding"),finding["description"]],[t("finding_sources"),finding["sources"]],
                        [t("finding_evidence"),finding["evidence_ids"]],[t("method"),finding["methodology"]],
                        [t("limitations"),finding["limitations"]],[t("observations"),finding["observations"]]]
                    parts.append("<article class='finding'><h3>"+_safe(finding["title"])+"</h3>"+self._html_table([[t("kind"),t("original_value")],*rows],empty_text=t("no_results"))+"</article>")
            elif index==7:
                for figure in section["figures"]:
                    rel=figure["path"].relative_to(figure["path"].parents[1]).as_posix()
                    parts.append(f"<figure class='figure'><img src='{_safe(rel)}' alt='{_safe(figure['title'])}' loading='lazy'><figcaption>{_safe(figure['title'])}</figcaption><p>{_safe(figure['description'])}</p><details><summary>{_safe(t('expand_figure'))}</summary><img src='{_safe(rel)}' alt='{_safe(figure['title'])}' loading='lazy'></details></figure>")
            if index==8:
                auto_and_limits=[row for row in section["rows"] if row[0] != t("investigator_interpretation")]
                parts.append(self._html_table([[t("kind"),t("conclusion_description")],*auto_and_limits],empty_text=t("no_results")))
                parts.append("<div class='conclusion'><h3>"+_safe(t("investigator_interpretation"))+"</h3>"+_safe(section["manual_interpretation"])+"</div>")
            if index==9: parts.append("<ul>"+"".join(f"<li>{_safe(item)}</li>" for item in section["annex_files"])+"</ul>")
            parts.append("</section>")
        parts.append("</body></html>")
        return "".join(parts)

    def _render_pdf(self, path, payload, charts):
        global _PDF_FONT_REGISTRATION
        if not _PDF_FONT_REGISTRATION:
            font_dir = ASSETS_DIR / "fonts"
            pdfmetrics.registerFont(TTFont("ElowenSans", str(font_dir / "Elowen-DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("ElowenSans-Bold", str(font_dir / "Elowen-DejaVuSans-Bold.ttf")))
            pdfmetrics.registerFontFamily("ElowenSans", normal="ElowenSans", bold="ElowenSans-Bold",
                italic="ElowenSans", boldItalic="ElowenSans-Bold")
            _PDF_FONT_REGISTRATION = True
        language=payload["language"]; t=lambda key,**values:_t(language,key,**values)
        styles=getSampleStyleSheet()
        styles.add(ParagraphStyle(name="EloTitle",parent=styles["Title"],fontName="ElowenSans-Bold",fontSize=26,leading=32,textColor=HexColor("#24583d"),alignment=TA_CENTER,spaceAfter=14))
        styles.add(ParagraphStyle(name="EloSubtitle",parent=styles["Normal"],fontName="ElowenSans",fontSize=12,textColor=HexColor("#496552"),alignment=TA_CENTER,spaceAfter=9))
        styles.add(ParagraphStyle(name="EloH1",parent=styles["Heading1"],fontName="ElowenSans-Bold",fontSize=17,leading=22,textColor=HexColor("#24583d"),spaceBefore=14,spaceAfter=10,keepWithNext=True))
        styles.add(ParagraphStyle(name="EloH2",parent=styles["Heading2"],fontName="ElowenSans-Bold",fontSize=11,leading=14,textColor=HexColor("#34743b"),spaceBefore=7,spaceAfter=4,keepWithNext=True))
        styles.add(ParagraphStyle(name="EloBody",parent=styles["BodyText"],fontName="ElowenSans",fontSize=9.3,leading=13.4,spaceAfter=5,wordWrap="CJK"))
        styles.add(ParagraphStyle(name="EloTiny",parent=styles["BodyText"],fontName="ElowenSans",fontSize=8,leading=10.2,wordWrap="LTR"))
        styles.add(ParagraphStyle(name="EloHead",parent=styles["BodyText"],fontName="ElowenSans-Bold",fontSize=8.2,leading=10.5,textColor=colors.white,wordWrap="LTR"))
        styles.add(ParagraphStyle(name="EloRtl",parent=styles["BodyText"],fontName="ElowenSans",fontSize=8.5,leading=12,spaceAfter=5,wordWrap="RTL",alignment=TA_RIGHT))
        styles.add(ParagraphStyle(name="EloTOC",parent=styles["Normal"],fontName="ElowenSans",fontSize=10,leading=16,leftIndent=8))
        supported_codepoints = set(pdfmetrics.getFont("ElowenSans").face.charToGlyph)
        def pdf_text(value):
            return _pdf_renderable_text(value, supported_codepoints, language)
        def pdf_paragraph(value):
            return _safe_paragraph(pdf_text(value))
        page_w,page_h=A4; left=16*mm; right=16*mm; top=17*mm; bottom=17*mm
        def page_chrome(canvas,doc):
            canvas.saveState()
            canvas.setFillColor(colors.white); canvas.rect(0,0,page_w,page_h,fill=1,stroke=0)
            if doc.page==1:
                canvas.restoreState(); return
            canvas.setStrokeColor(HexColor("#b8d3b1")); canvas.setFillColor(HexColor("#567360")); canvas.setFont("ElowenSans",8)
            canvas.line(left,page_h-13*mm,page_w-right,page_h-13*mm)
            canvas.drawString(left,page_h-10*mm,pdf_text(t("brand")))
            canvas.drawRightString(page_w-right,page_h-10*mm,pdf_text(payload["record"]["case_number"]))
            canvas.line(left,12*mm,page_w-right,12*mm)
            canvas.drawString(left,8*mm, f"{t('report_id')}: {payload['id']}")
            canvas.restoreState()
        frame=Frame(left,bottom,page_w-left-right,page_h-top-bottom,id="normal",leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
        doc=_ReportDocument(str(path),pagesize=A4,leftMargin=left,rightMargin=right,topMargin=top,bottomMargin=bottom,title=t("cover"),author="Elowen")
        doc.addPageTemplates([PageTemplate(id="Cover",frames=frame,onPage=page_chrome),PageTemplate(id="Body",frames=frame,onPage=page_chrome)])
        story=[]
        logo=charts.get("logo_png")
        if logo: story.extend([Spacer(1,20*mm),Image(str(logo),width=43*mm,height=43*mm,kind="proportional",hAlign="CENTER"),Spacer(1,8*mm)])
        story.extend([Paragraph(_safe(t("brand")),styles["EloSubtitle"]),Paragraph(_safe(t("cover")),styles["EloTitle"]),
            Paragraph(_safe(payload["slogan"]),styles["EloSubtitle"]),Spacer(1,12*mm)])
        cover_rows=[[Paragraph(f"<b>{_safe(t('case_number'))}</b>",styles["EloBody"]),Paragraph(_safe(payload["record"]["case_number"]),styles["EloBody"])],
            [Paragraph(f"<b>{_safe(t('evidence_id'))}</b>",styles["EloBody"]),Paragraph(_safe(payload["record"]["evidence_id"]),styles["EloTiny"])],
            [Paragraph(f"<b>{_safe(t('result_sha256'))}</b>",styles["EloBody"]),Paragraph(_safe(payload["run"]["result_sha256"]),styles["EloTiny"])],
            [Paragraph(f"<b>{_safe(t('generated_at'))}</b>",styles["EloBody"]),Paragraph(_safe(payload["generated_at"]),styles["EloBody"])]]
        cover_table=Table(cover_rows,colWidths=[54*mm,124*mm]); cover_table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),HexColor("#f1f6ef")),("BOX",(0,0),(-1,-1),.8,HexColor("#b8d3b1")),("INNERGRID",(0,0),(-1,-1),.35,HexColor("#d4e2d0")),("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),9),("RIGHTPADDING",(0,0),(-1,-1),9),("TOPPADDING",(0,0),(-1,-1),8),("BOTTOMPADDING",(0,0),(-1,-1),8)])); story.append(cover_table)
        if payload["legacy"]: story.extend([Spacer(1,10*mm),Paragraph(_safe(t("v1_notice")),styles["EloBody"])])
        story.extend([NextPageTemplate("Body"),PageBreak(),_section_heading(t("contents"),styles["EloH1"],None),Spacer(1,4*mm)])
        toc=TableOfContents(); toc.levelStyles=[styles["EloTOC"]]; story.extend([toc,PageBreak()])
        table_style=[("BACKGROUND",(0,0),(-1,0),HexColor("#24583d")),("TEXTCOLOR",(0,0),(-1,0),colors.white),
            ("GRID",(0,0),(-1,-1),.3,HexColor("#c9d8c4")),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,HexColor("#f7f9f5")]),
            ("LEFTPADDING",(0,0),(-1,-1),5),("RIGHTPADDING",(0,0),(-1,-1),5),
            ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3)]
        def pdf_table(rows, *, col_widths=None):
            if not rows: return Paragraph(pdf_paragraph(t('no_results')),styles["EloBody"])
            if len(rows)==1:
                rows=[rows[0],[t("no_results")]+[""]*max(0,len(rows[0])-1)]
            width=page_w-left-right
            if col_widths is None:
                sample=rows[:min(len(rows),32)]
                weights=[]
                for column in range(len(rows[0])):
                    header_length=len(self._value_text(rows[0][column]))
                    longest=max((len(self._value_text(row[column])) for row in sample
                        if column<len(row)),default=8)
                    useful_length=max(header_length,min(longest,max(16,header_length*2)))
                    weights.append(min(52,max(12,useful_length))**0.65)
                total=sum(weights) or 1
                widths=[width*weight/total for weight in weights]
            else:
                widths=col_widths
            def pdf_value(value, available_width, depth=0):
                if isinstance(value, dict) and value and depth < 7:
                    nested=[]
                    label_width=max(24,available_width*.38)
                    value_width=max(24,available_width-label_width)
                    for key in sorted(value,key=str):
                        label=str(key).replace("_"," ").strip().capitalize()
                        nested.append([
                            Paragraph(_safe_paragraph(pdf_text(label)),styles["EloTiny"]),
                            pdf_value(value[key],value_width-8,depth+1),
                        ])
                    detail=Table(nested,colWidths=[label_width,value_width],splitByRow=1,hAlign="LEFT")
                    detail.setStyle(TableStyle([
                        ("GRID",(0,0),(-1,-1),.25,HexColor("#d4e2d0")),
                        ("BACKGROUND",(0,0),(0,-1),HexColor("#f1f6ef")),
                        ("VALIGN",(0,0),(-1,-1),"TOP"),
                        ("LEFTPADDING",(0,0),(-1,-1),3),
                        ("RIGHTPADDING",(0,0),(-1,-1),3),
                        ("TOPPADDING",(0,0),(-1,-1),3),
                        ("BOTTOMPADDING",(0,0),(-1,-1),3),
                    ]))
                    return detail
                visible=pdf_text(self._value_text(value))
                contains_rtl=any("\u0590" <= char <= "\u08ff" for char in visible)
                return Paragraph(_safe_paragraph(visible),styles["EloRtl" if contains_rtl else "EloTiny"])
            data=[]
            for row_index,row in enumerate(rows):
                cells=[]
                for column,cell in enumerate(row):
                    column_width=widths[min(column,len(widths)-1)] if widths else width
                    if row_index==0:
                        cells.append(Paragraph(_safe_paragraph(pdf_text(cell)),styles["EloHead"]))
                    else:
                        cells.append(pdf_value(cell,column_width-10))
                data.append(cells)
            table=Table(data,colWidths=widths,repeatRows=1,splitByRow=1,hAlign="LEFT")
            table.setStyle(TableStyle(table_style)); return table
        for index,section in enumerate(payload["sections"]):
            story.append(CondPageBreak(58*mm))
            story.append(_section_heading(f"{index+1:02d}. {section['title']}",styles["EloH1"],0))
            if index in (0,1,2,3,4,8):
                value_heading=t("conclusion_description") if index==8 else t("original_value")
                story.append(pdf_table([[t("kind"),value_heading],*section["rows"]],col_widths=[54*mm,124*mm]))
            elif index==5:
                story.append(Paragraph(_safe(t("results_total")),styles["EloH2"]))
                story.append(pdf_table([[t("kind"),t("count")],*section["totals"]],col_widths=[124*mm,54*mm]))
                story.append(Paragraph(_safe(t("results_scope")),styles["EloH2"]))
                story.append(pdf_table([[t("kind"),t("original_value")],*section["scope_rows"]],col_widths=[54*mm,124*mm]))
                for title,rows in section["tables"].items():
                    story.append(Paragraph(_safe(title),styles["EloH2"]))
                    story.append(pdf_table(rows))
                story.append(Paragraph(pdf_text(t("document_details")),styles["EloH2"]))
                if not section.get("document_cards"):
                    story.append(Paragraph(pdf_paragraph(t("no_document_results")),styles["EloBody"]))
                for card in section.get("document_cards",[]):
                    story.append(Paragraph(pdf_text(card["attachment_name"]),styles["EloH2"]))
                    story.append(pdf_table([[t("kind"),t("original_value")],*card["rows"]],
                        col_widths=[52*mm,126*mm]))
                if len(section["selected_messages"])>1:
                    story.append(Paragraph(_safe(t("selected_messages")),styles["EloH2"]))
                    story.append(pdf_table(section["selected_messages"]))
            elif index==6:
                if not section["findings"]: story.append(Paragraph(_safe(t('no_findings')),styles["EloBody"]))
                for finding in section["findings"]:
                    summary=f"{t('finding_id')}: {finding['id']} · {t('rule')}: {finding['rule_id']} ({finding['rule_version']}) · {t('review_status')}: {finding['status']} · {t('relevance')}: {finding['relevance']}"
                    rows=[[t("kind"),t("original_value")],[t("title"),finding["title"]],[t("description_finding"),finding["description"]],
                        [t("finding_sources"),"\n".join(finding["sources"]) or "—"],[t("finding_evidence"),", ".join(finding["evidence_ids"]) or "—"],
                        [t("method"),finding["methodology"]],[t("limitations"),finding["limitations"]],[t("observations"),finding["observations"]]]
                    story.append(KeepTogether([Paragraph(pdf_paragraph(summary),styles["EloBody"]),pdf_table(rows,col_widths=[48*mm,130*mm]),Spacer(1,5*mm)]))
            elif index==7:
                for figure in section["figures"]:
                    story.append(CondPageBreak(120*mm))
                    story.append(KeepTogether([Paragraph(pdf_text(figure["title"]),styles["EloH2"]),
                        Paragraph(pdf_paragraph(figure["description"]),styles["EloBody"]),
                        Image(str(figure["path"]),width=166*mm,height=90*mm,kind="proportional")]))
            elif index==9:
                story.append(pdf_table([[t("kind"),t("original_value")],*section["rows"]],col_widths=[54*mm,124*mm]))
                for item in section["annex_files"]: story.append(Paragraph("• "+_safe(item),styles["EloBody"]))
            story.append(Spacer(1,3*mm))
        doc.multiBuild(story,canvasmaker=lambda *args,**kwargs: _PageCountCanvas(
            *args,page_label=t("page"),page_of=t("page_of"),**kwargs))
