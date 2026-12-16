import ast
import json
import re
from pathlib import Path

from elowen.reports.report_engine import _display_code, _display_status, _pdf_renderable_text


ROOT = Path(__file__).parents[1]


def _catalog(name):
    path = ROOT / "assets" / "languages" / name
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    return json.loads(text), text


def test_ui_and_report_catalogs_are_utf8_complete_and_placeholder_consistent():
    for spanish_name, english_name in (("es.json", "en.json"),
                                       ("report_es.json", "report_en.json")):
        spanish, spanish_text = _catalog(spanish_name)
        english, english_text = _catalog(english_name)
        assert set(spanish) == set(english)
        assert "\ufffd" not in spanish_text + english_text
        assert "\u00c3\u00b1" not in spanish_text
        assert "\u00c3\u00a1" not in spanish_text
        assert "\u00e2\u20ac" not in spanish_text + english_text
        for key in spanish:
            es_value, en_value = str(spanish[key]), str(english[key])
            assert not re.search(r"\w\?\w", es_value), key
            assert not re.search(r"\w\?\w", en_value), key
            es_fields = set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", es_value))
            en_fields = set(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", en_value))
            assert es_fields == en_fields, key
            assert es_value != key and en_value != key


def test_application_text_resources_decode_as_utf8_without_known_mojibake():
    mojibake = ("\ufffd", "\u00c3\u00a1", "\u00c3\u00b1", "\u00e2\u20ac")
    extensions = {".py", ".json", ".html", ".htm", ".md", ".txt", ".svg"}
    for folder in (ROOT / "elowen", ROOT / "assets", ROOT / "docs"):
        for path in folder.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            text = path.read_bytes().decode("utf-8")
            assert not any(marker in text for marker in mojibake), path.relative_to(ROOT)


def test_all_static_ui_translation_calls_exist_in_both_languages():
    used = set()
    for source_path in (ROOT / "elowen" / "ui").glob("*.py"):
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(source_path))
        for node in ast.walk(tree):
            if (not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name)
                    or node.func.id != "tr" or not node.args):
                continue
            value = node.args[0]
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                if "." in value.value and not value.value.endswith("."):
                    used.add(value.value)
    for language in ("es", "en"):
        catalog, _ = _catalog(f"{language}.json")
        assert used <= set(catalog), sorted(used - set(catalog))

    report_source = (ROOT / "elowen" / "reports" / "report_engine.py").read_text(encoding="utf-8")
    report_tree = ast.parse(report_source)
    report_used = set()
    for node in ast.walk(report_tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id in {"_t", "t"}:
            args = node.args[1:2] if node.func.id == "_t" else node.args[:1]
            for arg in args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    report_used.add(arg.value)
    for language in ("es", "en"):
        catalog, _ = _catalog(f"report_{language}.json")
        assert report_used <= set(catalog), sorted(report_used - set(catalog))


def test_ui_analysis_and_integrity_status_labels_exist_in_both_catalogs():
    from elowen.ui.analysis_page import ANALYSIS_STATUS_KEYS, INTEGRITY_STATUS_KEYS

    for language in ("es", "en"):
        catalog, _ = _catalog(f"{language}.json")
        assert set(ANALYSIS_STATUS_KEYS.values()) <= set(catalog)
        assert set(INTEGRITY_STATUS_KEYS.values()) <= set(catalog)


def test_intelligence_dynamic_category_labels_are_localized_in_both_languages():
    for language, expected in (("es", {"participant": "Participante observado", "conversation": "Conversación",
                                       "TEXT": "Texto", "SYSTEM": "Mensaje del sistema"}),
                               ("en", {"participant": "Observed participant", "conversation": "Conversation",
                                       "TEXT": "Text", "SYSTEM": "System message"})):
        catalog, _ = _catalog(f"{language}.json")
        for code, label in expected.items():
            category = "message_type" if code in {"TEXT", "SYSTEM"} else "network_kind"
            assert catalog[f"intelligence.{category}.{code}"] == label
            assert catalog[f"intelligence.{category}.{code}"] != code


def test_technical_statuses_are_translated_without_changing_internal_codes():
    spanish, _ = _catalog("report_es.json")
    english, _ = _catalog("report_en.json")
    for language, catalog in (("es", spanish), ("en", english)):
        expected = {
            "AVAILABLE": catalog["available"],
            "READABLE": catalog["readable"],
            "REFERENCED_MISSING": catalog["referenced_missing"],
            "MEDIA_OMITTED": catalog["media_omitted"],
            "AMBIGUOUS_MATCH": catalog["ambiguous_match"],
            "VERIFIED": catalog["verified"],
            "MODIFIED": catalog["modified"],
            "UNKNOWN": catalog["unknown"],
            "COMPLETED": catalog["completed"],
            "FAILED": catalog["failed"],
        }
        for code, label in expected.items():
            assert _display_code(language, code) == label
            assert _display_code(language, code) != code
        assert _display_status(language, "CANDIDATE") == catalog["candidate"]
    # Unknown technical data remains available verbatim for forensic transparency.
    assert _display_code("es", "FUTURE_INTERNAL_CODE") == "FUTURE_INTERNAL_CODE"


def test_report_uses_bundled_unicode_fonts_and_marks_unsupported_glyphs():
    assets = ROOT / "assets" / "fonts"
    assert (assets / "Elowen-DejaVuSans.ttf").is_file()
    assert (assets / "Elowen-DejaVuSans-Bold.ttf").is_file()
    license_text = (assets / "LICENSE_DEJAVU.txt").read_text(encoding="utf-8")
    assert "Permission is hereby granted" in license_text
    assert _pdf_renderable_text("A🙂", {ord("A")}) == (
        "A[U+1F642 unsupported glyph; exact source in annexes.json]")
