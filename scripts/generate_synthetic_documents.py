"""Create a local synthetic WhatsApp ZIP containing six document formats and edge cases."""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import zipfile
from lxml import etree


FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)
FIXED_PDF_ID = b"ElowenSynthetic1"
FIXED_OOXML_MODIFIED = b"2020-01-01T00:00:00Z"
DCTERMS_NAMESPACE = "http://purl.org/dc/terms/"


def _office_zip(payload: bytes) -> bytes:
    """Normalize package-member order/timestamps for repeatable OOXML fixtures."""
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload), "r") as source, zipfile.ZipFile(
            output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as target:
        for name in sorted(source.namelist()):
            member_payload = source.read(name)
            if name == "docProps/core.xml":
                member_payload = _normalize_ooxml_modified(member_payload)
            info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            target.writestr(info, member_payload, compress_type=zipfile.ZIP_DEFLATED,
                            compresslevel=9)
    return output.getvalue()


def _normalize_ooxml_modified(payload: bytes) -> bytes:
    """Replace library-generated save-time core metadata in synthetic packages."""
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True,
        remove_blank_text=False, recover=False, huge_tree=False)
    root = etree.fromstring(payload, parser)
    if root.getroottree().docinfo.doctype:
        raise ValueError("Synthetic OOXML core properties must not contain a DTD.")
    modified = root.find(f"{{{DCTERMS_NAMESPACE}}}modified")
    if modified is None:
        raise ValueError("Synthetic OOXML package has no core modified timestamp.")
    modified.text = FIXED_OOXML_MODIFIED.decode("ascii")
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def _pdf(*, encrypted=False, damaged=False):
    if damaged:
        return b"%PDF-1.7\nsynthetic damaged document\n"
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, ByteStringObject, DecodedStreamObject,
        DictionaryObject, NameObject)

    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=200)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica")})
    font_ref = writer._add_object(font)
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):
        DictionaryObject({NameObject("/F1"): font_ref})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 14 Tf 36 120 Td (Synthetic PDF document text) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_metadata({"/Title": "Synthetic report", "/Author": "Synthetic fixture"})
    fixed = ByteStringObject(FIXED_PDF_ID)
    writer._file_identifiers = ArrayObject((fixed, fixed))
    if encrypted:
        writer.encrypt("synthetic-only-password", owner_password="synthetic-owner",
                       algorithm="RC4-40")
        # Fixed file identifiers preserve the fixture bytes while keeping standard PDF encryption.
        writer._file_identifiers = ArrayObject((fixed, fixed))
    output = io.BytesIO(); writer.write(output)
    return output.getvalue()


def build_synthetic_pdf(*, encrypted=False, damaged=False):
    """Build one isolated PDF fixture without invoking any OOXML writers."""
    return _pdf(encrypted=encrypted, damaged=damaged)


def _docx():
    from docx import Document
    document = Document()
    document.add_heading("Synthetic document", level=1)
    document.add_paragraph("Synthetic DOCX paragraph.")
    document.add_table(rows=1, cols=2).rows[0].cells[0].text = "Synthetic table cell"
    document.core_properties.title = "Synthetic DOCX"
    document.core_properties.author = "Synthetic fixture"
    document.core_properties.created = datetime(2020, 1, 1)
    document.core_properties.modified = datetime(2020, 1, 1)
    return _office_zip(_save(document))


def _save(document):
    output = io.BytesIO(); document.save(output)
    return output.getvalue()


def _xlsx():
    from openpyxl import Workbook
    workbook = Workbook(); sheet = workbook.active; sheet.title = "Synthetic inventory"
    sheet.append(("Item", "Quantity", "Formula"))
    sheet.append(("synthetic sample", 2, "=B2+1"))
    workbook.properties.title = "Synthetic XLSX"
    workbook.properties.creator = "Synthetic fixture"
    fixed = datetime(2020, 1, 1)
    workbook.properties.created = fixed; workbook.properties.modified = fixed
    output = io.BytesIO(); workbook.save(output)
    return _office_zip(output.getvalue())


def _pptx():
    from pptx import Presentation
    from pptx.util import Inches
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    shape.text = "Synthetic PPTX slide text"
    table = slide.shapes.add_table(1, 1, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "Synthetic slide table"
    props = presentation.core_properties
    props.title = "Synthetic PPTX"; props.author = "Synthetic fixture"
    props.created = datetime(2020, 1, 1); props.modified = datetime(2020, 1, 1)
    return _office_zip(_save(presentation))


def build_fixture_files():
    """Return deterministic names and wholly fictional document payloads."""
    return {
        "documents/report.pdf": _pdf(),
        "documents/contract.docx": _docx(),
        "documents/inventory.xlsx": _xlsx(),
        "documents/slides.pptx": _pptx(),
        "documents/notes.txt": "Synthetic TXT document.\n".encode("utf-8"),
        "documents/records.csv": b"item,count\nsynthetic,2\n",
        "documents/damaged.pdf": _pdf(damaged=True),
        "documents/encrypted.pdf": _pdf(encrypted=True),
        "left/shared.pdf": _pdf(),
        "right/shared.pdf": _pdf(),
    }


def build_archive_payload():
    chat = (
        "08/12/2026, 10:00 - Synthetic Operator: documents/report.pdf documents/contract.docx "
        "documents/inventory.xlsx documents/slides.pptx documents/notes.txt documents/records.csv\n"
        "08/12/2026, 10:01 - Synthetic Operator: documents/damaged.pdf documents/encrypted.pdf\n"
        "08/12/2026, 10:02 - Synthetic Operator: missing.pdf shared.pdf\n"
    ).encode("utf-8")
    entries = {"chat.txt": chat, **build_fixture_files()}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for name, payload in entries.items():
            info = zipfile.ZipInfo(name, FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            archive.writestr(info, payload, compress_type=zipfile.ZIP_DEFLATED,
                             compresslevel=9)
    return output.getvalue(), entries


def _validate_target(path):
    target = Path(path).expanduser().resolve()
    project = Path(__file__).resolve().parents[1]
    protected = (project, Path.home() / "Elowen",
        Path.home() / "Documents" / "ELOWEN-Antigravity" / "Elowen")
    for root in protected:
        try:
            target.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError("El destino debe estar fuera del proyecto y de los proyectos protegidos.")
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise ValueError("El destino debe ser una carpeta vacía; no se sobrescribe contenido.")
    return target


def generate(output_dir):
    target = _validate_target(output_dir)
    payload, entries = build_archive_payload()
    archive_path = target / "elowen_document_intelligence_synthetic.zip"
    manifest_path = target / "elowen_document_intelligence_synthetic.manifest.json"
    with archive_path.open("xb") as stream:
        stream.write(payload)
    manifest = {"synthetic_only": True, "generator": "elowen-synthetic-documents-1.0",
        "archive": archive_path.name,
        "archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "encrypted_pdf_password": "synthetic-only-password",
        "members": [{"name": name, "size_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest()} for name, payload in entries.items()],
        "cases": ["six supported formats", "damaged PDF", "encrypted PDF",
            "missing reference", "ambiguous shared.pdf basename"]}
    with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
    return archive_path, manifest_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", help="new or empty directory outside the project")
    args = parser.parse_args()
    try:
        archive, manifest = generate(args.output_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"archive": str(archive), "manifest": str(manifest)}, indent=2))


if __name__ == "__main__":
    main()
