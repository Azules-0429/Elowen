# Elowen R5.4.5 — User Manual

Elowen is an independent academic application for local review of files and exports related to WhatsApp. It is not affiliated with WhatsApp or Meta. This manual describes modules present in the interface; supported format and codec variants are limited to those documented in [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

## Contents

- [Before you start](#before-start)
- [Recommended forensic workflow](#forensic-workflow)
- [Navigation modules](#navigation-modules)
- [Prepare synthetic evidence](#synthetic-evidence)
- [Cases, evidence, and integrity](#cases-evidence)
- [Conversations and observed contacts](#conversations-contacts)
- [EIE — Intelligent Analysis](#eie-analysis)
- [Documents](#documents)
- [Locations](#locations)
- [Findings, audit, and reports](#findings-audit)
- [Interpretation and general limits](#interpretation-limits)
- [Delivery and publication status](#delivery-status)

<a id="before-start"></a>
## Before you start

1. Install source mode using [`INSTALLATION.md`](INSTALLATION.md), or use the R5.4.5 distribution authorized for internal use.
2. Choose **Español** or **English** and a light or dark theme in the sidebar preferences. The sidebar can collapse; the context bar shows available selected identifiers.
3. Use synthetic fixtures to learn or test the workflow. Do not point a demonstration data store at an existing investigation.

The application keeps the active case and its evidence, working-copy, analysis, and EIE-run selections scoped together. When a parent changes, incompatible descendant selections are invalidated; check the context bar before running actions.

<a id="forensic-workflow"></a>
## Recommended forensic workflow

```mermaid
flowchart TD
    A[Create or select a case] --> B[Import evidence]
    B --> C[Verify integrity]
    C --> D[Create and verify working copy]
    D --> E[Analyze conversation export]
    E --> F[Review messages, attachments, dates, and warnings]
    F --> G[Run EIE explicitly]
    G --> H[Review contacts, network, timeline, and findings]
    G --> I[Review documents or locations]
    H --> J[Review audit]
    I --> J
    J --> K[Generate and verify PDF/HTML package]
```

Navigation by itself does not start analysis. Operations that read evidence require an explicit action and verify the selected copy's provenance.

<a id="navigation-modules"></a>
## Navigation modules

| Label | Use |
|---|---|
| **Home / Inicio** | Workspace overview and initial shortcuts. |
| **Forensic cases / Casos forenses** | Create and select cases and review their recorded information. |
| **Evidence / Evidencias** | Import files into a case, review the inventory, and create verified working copies. |
| **Integrity / Integridad** | Run integrity checks for available records and copies. |
| **Conversations / Conversaciones** | Analyze a supported export and review conversations and messages. |
| **Contacts and groups / Contactos y grupos** | Review participant labels, observed phone values, and extracted groups. |
| **Multimedia / Multimedia** | Review physical attachments, references, and the local media viewer. |
| **Timeline / Cronología** | Review original/normalized dates and temporal distributions. |
| **Communication network / Red de comunicaciones** | Review calculated participant-to-conversation relationships for a selected EIE run. |
| **Findings / Hallazgos** | Review candidate observations, their status, and investigator decisions. |
| **Reports / Informes** | Generate the PDF + HTML package and verify an existing package. |
| **Audit / Auditoría** | Review events, filters, details, the SHA-256 chain, and audit exports. |
| **Documents / Documentos** | Inventory and analyze documents from verified copies; review their viewers and inspector. |
| **Locations / Ubicaciones** | Explicitly load observations from an EIE run and review them on the local map. |

<!-- Screenshot placeholder: sidebar navigation and context bar in English and Spanish. -->

<a id="synthetic-evidence"></a>
## Prepare synthetic evidence

The generators do not overwrite files and require an existing, empty output directory. Run CMD from the project root. Use new folders under Documents; do not reuse output folders.

```cmd
set "DEMO_ROOT=%USERPROFILE%\Documents\Elowen-Synthetic-Manual"
mkdir "%DEMO_ROOT%"
mkdir "%DEMO_ROOT%\multimedia"
mkdir "%DEMO_ROOT%\documents"
mkdir "%DEMO_ROOT%\geospatial"
scripts\generate_synthetic_multimedia.cmd "%DEMO_ROOT%\multimedia"
scripts\generate_synthetic_documents.cmd "%DEMO_ROOT%\documents"
scripts\generate_synthetic_geospatial.cmd "%DEMO_ROOT%\geospatial"
```

Each output folder must be empty when its generator runs. Generated ZIPs and manifests contain fictional data. To keep application data separate, choose a new synthetic store:

```cmd
set "ELOWEN_SOURCE_DATA_DIR=%LOCALAPPDATA%\Elowen\synthetic-manual"
scripts\run_source_windows.cmd
```

In **Forensic cases**, create a practice case; in **Evidence**, import the appropriate synthetic ZIP and follow the integrity controls. These generators support specific demonstrations; they do not represent compatibility with every real export format.

<a id="cases-evidence"></a>
## Cases, evidence, and integrity

### Forensic cases

Use **Create new case / Crear nuevo caso**, complete the requested details, and select the active case. Descriptive fields are declared case information; Elowen does not authenticate the person who enters them. This manual does not assume a case close, archive, or delete feature.

### Evidence

Select the case, choose **Import evidence / Importar evidencia**, select practice files, and provide the declared operator label when requested. Elowen adds the files to its inventory, calculates hashes, and records the source reference. An operator label is not authentication.

Select a row and create a copy with **Create verified working copy / Crear copia de trabajo verificada** or the equivalent page control. Verify the copy before analysis. Do not analyze the original at its external location or change preserved evidence bytes.

### Integrity

Use **Verify integrity / Verificar integridad** to recheck selected material. A matching SHA-256 detects changes relative to the recorded value; it is not a digital signature, authentication, immutability, or proof of authorship. If verification fails, do not proceed as if provenance were valid.

<a id="conversations-contacts"></a>
## Conversations and observed contacts

In **Conversations**, choose the case, evidence, and working copy. Configure only what is known:

- **Date interpretation / Interpretación de fecha**: select an appropriate format; ambiguous values are not converted into a certain date by inference.
- **Optional IANA timezone / Zona IANA opcional**: use it only when there is a basis for normalization. A message without an explicit zone does not acquire an original timezone through this option.
- **Conversation type / Tipo de conversación** and **Declared owner / Propietario declarado**, when applicable. The owner is a declared label associated with an observed participant, not an authenticated identity.

Click **Analyze evidence / Analizar evidencia**. Review the conversation/message, observed contacts and groups, physical multimedia and file references, timeline, statistics, and warnings tabs. Filters include text, date, participant, direction, conversation, and attachment presence. Double-click or use reference controls to navigate to related messages or attachments when a link is resolved.

Names and phone values are observed source content. An unrecognized line can create a warning; valid continuation lines remain part of the preceding message. Attachment associations use exact literal filenames: ambiguous and missing references remain visible, and no fictional physical files are created.

The **Contacts and groups / Contactos y grupos** parser tab summarizes conversation participants and groups. The **Contacts** tab within EIE has a different purpose: importing VCF from a verified copy and reviewing declared contacts and correlations. It does not merge identities.

<!-- Screenshot placeholder: synthetic analysis showing messages, groups, and warnings. -->

<a id="eie-analysis"></a>
## EIE — Intelligent Analysis

EIE is local and deterministic. Select one completed analysis and review the available configuration: active rules, literal keywords, activity threshold, conversation scope, and, in advanced settings, date interval and perceptual distance. Enter a declared operator name if prompted. Click **Intelligent Analysis / Análisis inteligente**; the cancel control requests that the work stop. Explicitly select the persisted run to review.

Related tabs provide:

- **Communication network**: participant-to-conversation relationships calculated within the selected scope.
- **Timeline**: derived measures and time buckets.
- **Findings**: rule candidates and manual observations, with filtering, details, review status, technical confirmation, rejection, editing, and JSON export available according to selection.
- **Multimedia**: inventory, search and type filters; technical inspector, references, timeline and linked findings; safe image view, local audio/video controls, and frame actions where enabled.
- **Contacts**: select a VCF item and verified working copy to import supported vCard 3.0/4.0 cards and review the results.

A candidate is a technical lead for review, not proof of identity, intent, editing, crime, or guilt. **Confirm technical observation / Confirmar observación técnica** records that the investigator reviewed a technical observation; it is not a legal conclusion. Correlation does not merge people.

### Interpreting multimedia

The physical attachment inventory can be reviewed without running EIE; specialized actions revalidate hashes and provenance. A safe image view is an in-memory derived presentation. Audio and video are decoded locally within limits; playback starts only after an explicit action. An offscreen interface or Qt state does not prove physical sound: confirm output by listening to the device. Not every container/codec profile is covered; see [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="documents"></a>
## Documents

In **Documents**, confirm the context bar, search by filename or extracted text, apply the format filter, select a row, and use **Analyze verified copy / Analizar copia verificada**. Refreshing the inventory does not start a document read.

| Format | Presentation |
|---|---|
| PDF | Pages, zoom control, extracted text, and local QtPdf rendering. |
| DOCX | Read-only paragraphs and tables, with declared properties. |
| XLSX | Worksheet selector, cells, formulas as text, and available stored values. |
| PPTX | Text and tables organized by slide, with declared properties. |
| TXT | Plain text using an explicitly supported encoding. |
| CSV | Tabular content; expressions are displayed as text. |

The inspector shows format, status, size, SHA-256, provenance, warnings, limits, and UTC analysis time. Lower tabs show message references, extracted text, and linked findings when available. A textual reference does not prove that a physical file exists; multiple matches are marked ambiguous. Macros, formulas, scripts, objects, and external links are never executed or followed. Encryption, damage, missing text, unsupported format, exceeded limits, or integrity failure are explicit states.

<!-- Screenshot placeholder: document inventory, PDF viewer, and technical inspector. -->

<a id="locations"></a>
## Locations

Select a completed EIE run matching the active case, evidence, copy, and analysis. Use **Load verified locations / Cargar ubicaciones verificadas**; loading requires this explicit action. Filter shared locations, declared metadata, or unknown locations; select observations in the inventory or timeline. The local map supports zoom, pan, centering, and an expanded view; coincident markers are visually grouped without removing inventory observations. Open the source message or attachment using the available controls.

Supported text coordinates and map links are parsed locally. No URL or online map service is queried. Natural Earth is general geographic context, not a navigation map or original evidence; a schematic fallback is identified if resources are missing or invalid. EXIF GPS is unauthenticated declared metadata. No observation establishes the physical presence of a person or device.

<!-- Screenshot placeholder: offline map, filters, timeline, and inspector in light and dark themes. -->

<a id="findings-audit"></a>
## Findings, audit, and reports

### Findings

Review the details, criteria, source, and limitations. Change review status only when appropriate; review history is retained. A JSON export is an output of the selected set and does not replace the canonical analytical result.

### Audit

Filter events by case, evidence, operation, or outcome; select an event to inspect details. **Verify chain / Verificar cadena** checks event continuity and hashes. JSON, CSV, or checkpoint export is available through the respective controls. The chain is not immutable storage, and an operator name does not establish identity; events should not contain message text.

### Reports

Select a case, evidence, analysis, and completed EIE run; enter the declared operator and manual conclusion. You may choose messages within the EIE scope and permitted multimedia derivatives. **Generate PDF + HTML report / Generar informe PDF + HTML** creates a new package with ten sections, annexes, and manifests. Use **Verify package / Verificar paquete** to check an existing package. Selection and hashes distinguish sources, results, and export derivatives. Reports do not authenticate source content or modify historical results.

<!-- Screenshot placeholder: report form, completion message, and package verification. -->

<a id="interpretation-limits"></a>
## Interpretation and general limits

- Analysis is limited to formats and variants actually supported; a recognized extension or signature does not guarantee successful decoding. No validated adapter exists for WhatsApp `msgstore` SQLite, and WhatsApp database decryption is not supported.
- Dates without a timezone remain timezone-free; ambiguous or invalid dates should not be presented as certain.
- Emails, phone values, URLs, coordinates, names, EXIF/XMP/IPTC, and findings are candidate observations or declared metadata, not identity, ownership, authenticity, or location verification.
- Evidence URLs are not opened; short map links are not resolved. Processing stays local; evidence is not sent to external services.
- Limits may restrict extraction, display, or derivatives. Review warnings and limitations instead of assuming an incomplete result is exhaustive.
- Hashes help detect changes against stored references; they are not digital signatures or authentication.
- Operator actions use declared labels. Elowen is not an authentication system or a judicial conclusion.

For technical and methodological details, see [`../FORENSIC_METHODOLOGY.md`](../FORENSIC_METHODOLOGY.md), [`../INTELLIGENCE_ENGINE.md`](../INTELLIGENCE_ENGINE.md), [`../MULTIMEDIA_ENGINE.md`](../MULTIMEDIA_ENGINE.md), [`../GEOSPATIAL_INTELLIGENCE.md`](../GEOSPATIAL_INTELLIGENCE.md), [`../ACADEMIC_COMPLIANCE.md`](../ACADEMIC_COMPLIANCE.md), and [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="delivery-status"></a>
## Delivery and publication status

- **Source code:** local installation was validated according to the results reported in the installation manual. See PUBLICATION_CONSENT_RECORD.md and PUBLICATION_STATUS.md.
- **R5.4.5 portable package:** internal use and private acceptance only.
- **Public binary:** redistribution remains blocked; this manual does not lift the block.

---

**Screenshots:** `Screenshot placeholder` comments mark locations for future captures. No real-session images are included; use synthetic data only.
