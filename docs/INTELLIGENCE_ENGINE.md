# Elowen Intelligence Engine (EIE)

## Purpose and interpretation

EIE is a fully local, deterministic pipeline over one completed analysis selected by the investigator. It has no external AI/reputation service and makes no network requests. It turns parser output into source-linked artifacts, metadata, statistics, communication relationships and candidate findings.

An artifact or rule match is an observation requiring review. EIE does not identify a real person, determine authorship or intent, classify a conversation as criminal, or infer guilt. A finding set to `CONFIRMED` records that an investigator validated a technical observation; it is not a legal conclusion.

## Architecture

- `elowen/analysis/intelligence_engine.py` coordinates one analysis run, pre/post provenance checks, canonical configuration, scoped data loading, persistence and audit events.
- `artifact_extractor.py` emits text matches with original value, normalized value when available, validation state, message/source reference, Unicode character offsets and rule version.
- `multimedia_analyzer.py` detects signatures independently from extensions and delegates bounded image/audio/video decoding to Pillow, ExifRead, defusedxml and PyAV. No executable tool is invoked. Derived images are stored with source and payload SHA-256 references in SQLite v9.
- `pattern_detector.py` applies stable rule IDs/versions and produces explanatory candidate findings with criteria, method and limitations.
- `correlation_engine.py` compares exact normalized artifact values; other analysis runs in the same case are re-verified first.
- `communication_analyzer.py` uses NetworkX for participant-to-conversation bipartite relationships and computes temporal distributions.
- `findings_manager.py` manages candidate/manual findings, review history, evidence/source relations and JSON export.
- `vcard_parser.py` reads bounded UTF-8 vCard 3.0/4.0 from a hash-verified working copy.
- `ui/intelligence_page.py` offers Intelligent Analysis, Network, Findings, Multimedia, Temporal Statistics and vCard Contacts in the existing PySide6 task runner.

SQLite schema v7 is additive. An intelligence run contains its case, one analysis/evidence ID, engine version, canonical configuration JSON/hash, processing dates, status, result hash and result-hash version. Artifacts store rule/version, value, source/message, character offsets, validation, processing time, warning and limitations. Findings link to evidence, messages and artifacts and retain revision history. Original case, evidence, work-copy and analysis tables are not rewritten.

The result_sha256 value (EIE_CANONICAL_JSON_SHA256_V2) identifies canonical analytical content for the selected source SHA-256, source-analysis configuration, EIE configuration and active rule versions, evidence correlations, source-linked artifacts, candidate observations, multimedia metadata, communication graph and timeline. The digest excludes random intelligence/analysis row IDs and execution timestamps; those remain in intelligence_runs, source/message foreign keys and chained audit records, which also record the result hash and version. Canonical JSON uses UTF-8, sorted object keys, compact separators and rejects NaN/Infinity. Unordered result collections are sorted by semantic fields and stable source coordinates. Evidence identity in correlation content is represented by evidence SHA-256 rather than a database row ID.

Schema v7 marks prior unversioned hashes as EIE_CANONICAL_JSON_SHA256_V1_LEGACY; their stored values are preserved and never recalculated. The engine does not reuse legacy rows as cached V2 results. New executions record V2 in the run row, summary and audit event. Review edits remain linked through finding revisions and the audit chain; they do not rewrite the original analytical result hash.

## Running and configuration

In the `Intelligent Analysis` page choose one completed analysis. The case selector scopes available runs. Options are:

- active rules, each with a stable ID and version;
- comma-separated literal keywords (up to 100, 128 characters each);
- minimum messages per local hour (2–10,000; default 25);
- optional inclusive local date bounds in `YYYY-MM-DD`;
- optional conversation within the selected run;
- the legacy `allow_external_tools` input is accepted for caller compatibility but normalized to false; no external tool is run.

No other case is processed. Cross-evidence correlates and duplicate SHA-256 checks use the same case only and re-verify completed analysis sources before including them. Failed-provenance prior analyses are excluded. Cancellation is checked between pipeline stages; no partial artifact/finding transaction is committed. A failure is recorded as a failed intelligence run and audit event.

The canonical configuration hash includes active rules, keywords, thresholds, date/conversation scope and external-tool opt-in. Repeating the same configuration on the same completed analysis returns the existing completed result and does not add duplicate candidates. Parser and intelligence runs remain separately addressable.

## Extracted artifacts

| Stable type | Extraction/normalization | Validation meaning |
|---|---|---|
| `EMAIL_TEXT` | Email-shaped text, case-folded for comparison | Syntax-shaped text only; ownership is not checked |
| `PHONE_TEXT` | Phone-shaped digit sequence, optional leading plus preserved | Plausible 7–15 digit presentation only; no carrier/country lookup |
| `URL_TEXT` | `http(s)` token with punctuation trimming | Stored, never fetched or reputation-checked |
| `IPV4`, `IPV6` | Address candidates checked by `ipaddress` | Format-valid address only; no owner, route or reputation lookup |
| `COORDINATE_TEXT` | Numeric pair with geographic range checks | Potential coordinate, not proof of where a device/person was |
| `FILE_REFERENCE` | Filename-like text for known media/document suffixes | Text match only; existence/content is independent |
| `KEYWORD_MATCH` | Investigator-configured case-insensitive literal occurrence | Match only; surrounding context remains necessary |
| `DELETION_INDICATOR`, `EDIT_INDICATOR` | Existing parser booleans | Export-format indicator only; does not recover or authenticate a database state |
| `EXIF_GPS_COORDINATE` | GPS tags decoded by Pillow | Declared EXIF metadata, unauthenticated |

Offsets are Python Unicode character offsets within `text_original`, not byte offsets or UTF-16 positions. Original message bytes/text and parser offsets stay unchanged. Regex false positives can occur; malformed IP candidates are retained with invalid status rather than silently described as valid.

## Deterministic rule catalogue

All rules have explicit IDs and version `1.0` in the initial engine. The default threshold is 25 messages per hour. The active-rules list controls candidate generation; artifact extraction remains source-linked and independent.

| Rule ID | Criterion | It does not establish |
|---|---|---|
| `MEDIA_MISSING_REFERENCE` | Parser persisted a `REFERENCED_MISSING` row | That a file existed or was deleted |
| `MEDIA_OMITTED` | Parser recognized an export omission marker | Contents of omitted media |
| `MEDIA_AMBIGUOUS_ASSOCIATION` | More than one same-name message match | Which message owns the file |
| `MEDIA_EXTENSION_MISMATCH` | Supported signature conflicts with declared extension | Malicious intent or file author |
| `MEDIA_UNREADABLE` | Bounded decoder/container read failed | Why the item is unreadable |
| `DUPLICATE_SHA256` | Two or more same-case attachment rows have equal registered SHA-256 | Copy direction, common author or intentional duplication |
| `MESSAGE_DELETION_INDICATOR` | Existing TXT parser marked a deletion phrase | Deleted-message recovery or source-database state |
| `MESSAGE_EDIT_INDICATOR` | Existing parser marked an edit literal | Authenticated edit history |
| `AMBIGUOUS_OR_INVALID_DATE` | Parser warning includes ambiguous/invalid/DST local time | A chosen timezone or exact event time |
| `TIMESTAMP_NORMALIZATION_INCONSISTENT` | With a configured IANA zone, stored UTC differs from a uniquely normalized local timestamp | Intentional timestamp alteration |
| `ACTIVITY_CONCENTRATION` | At least configured messages for one observed participant in a local-hour bucket | Suspicion, coordination or wrongdoing |
| `CONFIGURED_KEYWORD` | Investigator keyword occurs in original message | Meaning without context or criminality |
| `CROSS_EVIDENCE_ARTIFACT` | Same artifact type and normalized value appear in different verified evidence IDs in one case | Identity, relationship or shared control |
| `INCOMPLETE_PROVENANCE` | At least one message lacks persisted source reference | Evidence manipulation by a person |

Every candidate includes descriptive title, criterion/methodology and a standard limitation. Keyword matches and activity thresholds remain informational. Relevance is an investigator priority field, never an automated risk/culpability score.

## Multimedia formats and limits

- Signatures currently recognized include JPEG, PNG, GIF, WebP, WAV/RIFF, MP3, OGG, FLAC, AIFF and ISO-BMFF/3GPP containers. Unknown bytes remain `UNKNOWN`.
- Extension and detected format are separate fields; mismatch is surfaced as warning/finding.
- Pillow image read returns format, dimensions, mode, orientation, EXIF date/make/model and validly decoded GPS values when present. EXIF is explicitly untrusted metadata.
- Input item maximum is 25 MiB. Pillow image limit is 20 megapixels. Internal image view accepts recognized raster signatures only, verifies before decoding, scales to 2048 pixels per edge and caps output at 8 MiB. View bytes are held in memory only and rendered from a verified ZIP working copy with zoom.
- PyAV records container/stream metadata for audio and video, decodes bounded audio samples for signal metrics/visualizations, and samples up to three video frames. Pillow/ExifRead parse available image metadata; standard XMP in JPEG uses `defusedxml`; IPTC is read through Pillow. EXIF/GPS/XMP/IPTC are not authenticated.
- PyAV 19.0.2 analyzes verified bytes in memory using its bundled native libraries. It extracts bounded frame samples and audio signals; QAudioSink playback is explicit and fed by locally decoded PCM. No ExifTool, FFmpeg executable, FFprobe, external player, PATH lookup or network access is involved.
- PyAV's presence does not mean every container or profile is supported. Only synthetic fixtures documented in `SUPPORTED_FORMATS.md` are validated. Distribution licensing for the PyAV/FFmpeg native libraries and codecs remains a release gate.

Media bytes are taken from a freshly parsed bounded ZIP only when its member name and SHA-256 match the attachment row from the completed analysis. Provenance is verified before analysis and again before persistence/preview. MD5/SHA-1/SHA-256 reference hashes are kept alongside detected metadata. Originals are never extracted or altered.

## Communication network and temporal analysis

NetworkX builds an undirected bipartite graph with `participant` and `conversation` nodes. An edge means the label was observed in that conversation; its weight is message count. Degree is number of connected conversations for a participant or observed participants for a conversation. SENT/RECEIVED counts and first/last source-local activity are edge metrics. Groups never create participant-to-participant edges; direction is the parser's observed direction relative to an optionally declared account owner.

Statistics include messages by source-local hour/day/weekday, local weekday-hour heatmap, participant, message type, and separate UTC-day bins when UTC was uniquely configured. Optional date and conversation filters scope selected-run messages. Ambiguous, missing or invalid timestamps are excluded from time buckets and counted. Timeline events list parser indicators, multimedia references and related finding IDs without repeating message bodies.

## vCard support and correlations

vCard 3.0/4.0 UTF-8 supports unfolded lines and declared `FN`/`N`, `TEL`, `EMAIL`, `UID`, `IMPP`, `X-WA-ID`, `X-ABUID`. It records card line range and source SHA-256. Size is capped at 10 MiB, line length 16,384 characters and contact count 10,000. It does not load external properties or interpret images/keys.

Contact-to-participant comparisons use only the parser's explicit phone field. Equal normalized digit/prefix values are `EXACT_PHONE_FORMAT`; equal digits with a different/missing plus prefix are `POSSIBLE_COUNTRY_PREFIX`; multiple matching records become `AMBIGUOUS_MULTIPLE_MATCHES`. Names are never used for automatic correlation and records are never merged. Phone comparison is not identity authentication.

## Findings workflow

Automatic rule outputs begin at `CANDIDATE`; manual findings are marked `MANUAL`. Investigators can update title, description, method, limitations, observations and informational relevance, and move status to `UNDER_REVIEW`, `CONFIRMED` or `REJECTED`. Every change is recorded in `finding_revisions` and the chained audit log; message body text is excluded from audit details. Source views retain evidence, source names, message IDs and parser line references. JSON export includes the finding/source/revision structure; the audit event includes export count and SHA-256, not the exported content.

## Explicit limits and deferred work

- No WhatsApp `msgstore.db` schema adapter has been validated against documented synthetic fixtures. SQLite signatures continue to be rejected by Block B; WAL/SHM and encrypted backups are not parsed/decrypted.
- ZIP-export media are analyzed only when the archive parser inventories a known media extension. No standalone image/video/audio evidence analysis flow is added in this block.
- Pillow does not authenticate EXIF. Metadata may be absent, stripped, forged or malformed.
- Decoder behavior depends on the installed/bundled PyAV native codecs; only named synthetic fixtures are validated. No transcription, speaker identification, authenticity or intent determination is provided.
- vCard charsets beyond UTF-8, quoted-printable, PHOTO/KEY and full RFC edge cases are unsupported.
- Cross-evidence matching is equality after documented normalization, not semantic/identity resolution. Time concentration is descriptive only.
- Derived multimedia artifacts are persisted in SQLite v9, with one digest for the source attachment and another for the generated PNG. Report bundles validate and include these derived figures with translated captions; they are not the original evidence.

## Synthetic validation

`tests/test_intelligence_engine.py` generates temporary ZIP/TXT/JPEG/PNG/WAV/VCF bytes and temporary SQLite databases. `tests/test_ui_forensics.py` exercises the PySide6 page offscreen at reduced/logical window dimensions. Run all tests with `scripts\run_tests.cmd`. No `workspace/` or `datasets/` material is used.

## Contexto de ejecución visible

La vista EIE debe conservar el contexto completo seleccionado y mostrar únicamente ejecuciones completadas compatibles con case/evidence/work-copy/analysis/conversation/date scope. La configuración JSON de una ejecución histórica es la fuente para evaluar su scope. Al cambiar controles de alcance se deselecciona el run anterior antes de limpiar paneles; un trabajo que termina con otro contexto conserva su resultado persistido, pero no se representa como si perteneciera a la selección actual.

## EIE 1.7.0 — asociación separada de presencia física

En ejecuciones nuevas, `attachments.availability` describe presencia/lectura física y no el número de mensajes que refieren al miembro: un miembro de ZIP con bytes verificables queda `AVAILABLE`, incluso si no tiene referencias o aparece en varias. Cada ocurrencia conserva su propio `reference_id` y `match_status`. Solo una mención que corresponda literalmente a varios miembros físicos candidatos se registra `AMBIGUOUS_MATCH`; los hallazgos de ambigüedad se derivan de esas filas de relación, nunca del estado físico. Las consultas y metadatos de una ejecución limitada conservan únicamente referencias del alcance elegido. El cambio de semántica incrementa EIE a 1.7.0; no altera ejecuciones históricas ni recalcula hashes.

La selección visual de ejecución se guarda en QSettings mediante una clave SHA-256 del contexto estructurado; el valor guarda solo el ID de la ejecución. Al restaurar, se vuelve a comprobar caso, evidencia, análisis y conversación/periodo. Un ID que no pertenezca al conjunto compatible no se selecciona.
