# Elowen R5.4.5

## Español

Elowen es una aplicación académica independiente para revisar localmente exportaciones de conversaciones y archivos asociados a WhatsApp. No está afiliada con WhatsApp ni Meta. Cada resultado debe interpretarse dentro de su fuente, alcance, procedencia y limitaciones.

### Video de demostración

[Ver en YouTube](https://youtu.be/pXDM6bRlNs8)

### Dataset sintético de práctica

Importe los tres ZIP individuales de [demo-data/reduced-no-h264](demo-data/reduced-no-h264/manifest.json). Consulte [el alcance y las instrucciones](docs/SYNTHETIC_PUBLIC_DATASET.md). No incluye el video/H.264 ni es el ZIP integral mostrado en el video.

### Objetivos

- Mantener evidencia, copias de trabajo, análisis y resultados identificables por sus IDs y hashes.
- Facilitar una revisión reproducible y local de conversaciones, adjuntos, documentos, medios y observaciones geoespaciales.
- Presentar advertencias, límites y procedencia junto con los resultados, sin convertir coincidencias en conclusiones de identidad o culpabilidad.

### Funcionalidades

- Registro de casos y evidencias, cálculo y verificación de hashes, copias de trabajo verificadas y eventos de auditoría.
- Análisis de exportaciones de conversaciones TXT/ZIP admitidas: mensajes, participantes, grupos, fechas, referencias a adjuntos y advertencias.
- EIE local y determinista: artefactos vinculados a fuentes, estadísticas, red de comunicaciones, cronología, candidatos de hallazgos y revisión de contactos vCard.
- Inventarios y visores multimedia locales; Document Intelligence para PDF, DOCX, XLSX, PPTX, TXT y CSV; revisión de ubicaciones con recursos Natural Earth locales.
- Informes PDF/HTML con diez secciones, anexos, manifiestos y verificación del paquete.

La extensión de un archivo no garantiza que su contenido se pueda leer. Los formatos y variantes probados se describen en [Formatos soportados](docs/SUPPORTED_FORMATS.md).

### Arquitectura

La interfaz PySide6 coordina módulos separados de dominio, servicios, análisis, persistencia SQLite y presentación. El EIE, los extractores documentales, la canalización multimedia, las ubicaciones y el motor de informes mantienen contextos, referencias de fuente, estados y limitaciones. Las operaciones de lectura se dirigen a copias de trabajo cuya procedencia se vuelve a verificar. Los eventos de auditoría no deben registrar texto de mensajes.

~~~mermaid
flowchart LR
    UI[Interfaz PySide6] --> APP[Servicios y contexto de investigación]
    APP --> CORE[Casos, evidencia, copias e integridad]
    APP --> PARSERS[Parser de conversaciones]
    PARSERS --> DB[(SQLite local)]
    APP --> EIE[EIE y extractores]
    EIE --> DB
    APP --> DOCS[Documentos y ubicaciones]
    DOCS --> DB
    APP --> REPORTS[Informes PDF y HTML]
    REPORTS --> PKG[Paquete verificable]
    CORE --> AUDIT[Auditoría local]
    EIE --> AUDIT
    DOCS --> AUDIT
    REPORTS --> AUDIT
~~~

### Tecnologías

Python 3.12, PySide6/Qt, SQLite, PyAV, Pillow, ExifRead, NumPy, Matplotlib, NetworkX, pypdf, python-docx, openpyxl, python-pptx, lxml y ReportLab. Las versiones de runtime están fijadas en requirements-source.txt. Las licencias y avisos disponibles se documentan en THIRD_PARTY_NOTICES.md y LICENSES/.

### Instalación rápida desde código fuente

La instalación inicial requiere conexión para obtener los wheels fijados. Abra CMD en una copia de trabajo de la fuente:

~~~cmd
set "ELOWEN_PYTHON=C:\path\to\Python312\python.exe"
scripts\install_source_windows.cmd
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
~~~

ELOWEN_PYTHON es opcional si hay un .venv válido, el launcher py -3.12 o uv. La ejecución fuente guarda datos por defecto en %LOCALAPPDATA%\Elowen\source-data; se puede seleccionar una carpeta nueva con ELOWEN_SOURCE_DATA_DIR. No ejecute la instalación sobre el staging cuya integridad se desea conservar: trabaje sobre una copia.

Consulte [Instalación ES](docs/es/INSTALLATION.md) o [Installation EN](docs/en/INSTALLATION.md), y los [manuales de usuario](docs/es/USER_MANUAL.md) / [User Manual](docs/en/USER_MANUAL.md).

### Pruebas

En un entorno autorizado, instale los requisitos de prueba separados y ejecute:

~~~cmd
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-source-tests.txt
scripts\run_tests.cmd
~~~

Los resultados históricos de instalación y pruebas se documentaron en registros internos del equipo; no se presentan aquí como una aprobación universal. Las pruebas sintéticas no sustituyen la revisión manual de una exportación autorizada ni la validación física de audio/video.

### Estructura del repositorio y documentación

- `elowen/`: interfaz, contratos, servicios, análisis, persistencia y presentación.
- `assets/`: icono, traducciones, temas, fuentes y cartografía local.
- `docs/`: arquitectura, metodología, formatos admitidos y manuales.
- `scripts/`: instalación, ejecución, pruebas y generadores de escenarios sintéticos.
- `tests/`: pruebas automatizadas; las pruebas de datos utilizan fixtures sintéticos.
- `demo-data/`: dataset sintético reducido para practicar.
- `LICENSES/`: licencias y avisos de terceros.

Documentos principales: [instalación ES](docs/es/INSTALLATION.md) ([PDF](docs/pdf/Manual_Instalacion_ES.pdf)), [installation EN](docs/en/INSTALLATION.md) ([PDF](docs/pdf/Manual_Instalacion_EN.pdf)), [manual ES](docs/es/USER_MANUAL.md) ([PDF](docs/pdf/Manual_Usuario_ES.pdf)), [user manual EN](docs/en/USER_MANUAL.md) ([PDF](docs/pdf/Manual_Usuario_EN.pdf)), [guía visual PDF](docs/pdf/Guia_Visual_Elowen.pdf), [validación independiente ES](docs/es/INDEPENDENT_VALIDATION.md) ([DOCX](docs/Protocolo_Validacion_Independiente.docx)), [estado de entrega académica](docs/es/ACADEMIC_SUBMISSION_STATUS.md), [dataset sintético reducido](docs/SYNTHETIC_PUBLIC_DATASET.md), [capturas públicas](docs/es/PUBLIC_SCREENSHOTS.md) ([inventario](docs/screenshots/INVENTARIO.csv)), [arquitectura](docs/ARCHITECTURE.md), [metodología](docs/FORENSIC_METHODOLOGY.md), [formatos admitidos](docs/SUPPORTED_FORMATS.md) y [cumplimiento académico](docs/ACADEMIC_COMPLIANCE.md).

### Límites

- No hay adaptador validado para la base WhatsApp msgstore ni descifrado de bases de datos cifradas.
- Las fechas sin zona siguen sin zona; las fechas ambiguas no se resuelven por inferencia.
- Participantes, números, metadatos y ubicaciones son valores observados o declarados, no identidades, autoría ni presencia física autenticadas.
- Las URL de evidencia no se abren ni consultan. Los enlaces cortos de mapas no se resuelven en línea.
- Los visores no ejecutan macros, fórmulas, scripts, objetos ni enlaces externos. Los límites pueden producir estados parciales o explícitos.
- La cadena SHA-256 detecta cambios frente a valores registrados; no es firma, autenticación ni almacenamiento inmutable.
- Los códecs y variantes multimedia admitidos están limitados a los casos documentados en docs/SUPPORTED_FORMATS.md.

### Privacidad

El análisis está diseñado para procesar localmente. No envíe evidencia, mensajes o metadatos a servicios externos. Para demostraciones utilice solo los fixtures sintéticos documentados. No guarde evidencia ni bases de investigación dentro del repositorio, de la carpeta de pruebas o de los directorios sintéticos.

### Licencia y distribución

El código y los recursos propios declaran GPL-3.0-or-later según el [consentimiento comunicado](PUBLICATION_CONSENT_RECORD.md). El alcance y las limitaciones se describen en [PUBLICATION_STATUS.md](PUBLICATION_STATUS.md); no se otorgan derechos sobre materiales de terceros. La distribución portátil R5.4.5 está reservada para uso interno y aceptación privada. La redistribución binaria pública permanece bloqueada.

### Créditos

Elowen integra Python, Qt/PySide6 y bibliotecas cuyos avisos se enumeran en THIRD_PARTY_NOTICES.md. El mapa utiliza datos Natural Earth v5.1.2 locales con procedencia y licencia en assets/cartography/natural-earth-5.1.2/. Las fuentes DejaVu incluyen su aviso en assets/fonts/. No se asignan nombres personales de autoría en este README.

## English

Elowen is an independent academic application for local review of conversation exports and files associated with WhatsApp. It is not affiliated with WhatsApp or Meta. Interpret every result in the context of its source, scope, provenance, and limitations.

### Demo video

[Watch on YouTube](https://youtu.be/pXDM6bRlNs8)

### Synthetic practice dataset

Import the three individual archives listed in [the reduced dataset manifest](demo-data/reduced-no-h264/manifest.json). See [scope and instructions](docs/SYNTHETIC_PUBLIC_DATASET.md). This does not include video/H.264 and is not the integral archive shown in the video.

### Goals

- Keep evidence, working copies, analyses, and results traceable through stable identifiers and hashes.
- Support reproducible local review of conversations, attachments, documents, media, and geospatial observations.
- Present warnings, limits, and provenance with results; do not turn matches into identity or guilt conclusions.

### Features

- Case and evidence records, hash calculation and verification, verified working copies, and audit events.
- Analysis of supported TXT/ZIP conversation exports: messages, participants, groups, dates, attachment references, and warnings.
- Local deterministic EIE: source-linked artifacts, statistics, communication network, timeline, candidate findings, and vCard contact review.
- Local multimedia inventory and viewers; Document Intelligence for PDF, DOCX, XLSX, PPTX, TXT, and CSV; location review with local Natural Earth resources.
- PDF/HTML reports with ten sections, annexes, manifests, and package verification.

A file extension does not guarantee readable content. Tested formats and variants are listed in [Supported formats](docs/SUPPORTED_FORMATS.md).

### Architecture

The PySide6 interface coordinates separate domain, service, analysis, SQLite persistence, and presentation modules. EIE, document extractors, multimedia pipeline, geospatial review, and report engine retain context, source references, states, and limitations. Read operations use working copies whose provenance is checked again. Audit events must not contain message text.

~~~mermaid
flowchart LR
    UI[PySide6 interface] --> APP[Services and investigation context]
    APP --> CORE[Cases, evidence, copies, integrity]
    APP --> PARSERS[Conversation parser]
    PARSERS --> DB[(Local SQLite)]
    APP --> EIE[EIE and extractors]
    EIE --> DB
    APP --> DOCS[Documents and locations]
    DOCS --> DB
    APP --> REPORTS[PDF and HTML reports]
    REPORTS --> PKG[Verifiable package]
    CORE --> AUDIT[Local audit]
    EIE --> AUDIT
    DOCS --> AUDIT
    REPORTS --> AUDIT
~~~

### Technologies

Python 3.12, PySide6/Qt, SQLite, PyAV, Pillow, ExifRead, NumPy, Matplotlib, NetworkX, pypdf, python-docx, openpyxl, python-pptx, lxml, and ReportLab. Runtime versions are pinned in requirements-source.txt. Available licenses and notices are documented in THIRD_PARTY_NOTICES.md and LICENSES/.

### Quick source installation

The initial installation requires Internet access to download pinned wheels. Open CMD in a working copy of the source:

~~~cmd
set "ELOWEN_PYTHON=C:\path\to\Python312\python.exe"
scripts\install_source_windows.cmd
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
~~~

ELOWEN_PYTHON is optional when a valid .venv, the py -3.12 launcher, or uv is available. Source mode stores data under %LOCALAPPDATA%\Elowen\source-data by default; choose a new directory with ELOWEN_SOURCE_DATA_DIR if needed. Do not install into a staging tree whose integrity must remain unchanged: use a separate working copy.

See [Installation ES](docs/es/INSTALLATION.md) or [Installation EN](docs/en/INSTALLATION.md), and the [user manuals](docs/es/USER_MANUAL.md) / [User Manual](docs/en/USER_MANUAL.md).

### Tests

In an authorized environment, install the separate test requirements and run:

~~~cmd
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-source-tests.txt
scripts\run_tests.cmd
~~~

Historical installation and test results were recorded in internal team documents; they are not presented here as universal approval. Synthetic tests do not replace manual review of an authorized export or physical audio/video validation.

### Repository structure and documentation

- `elowen/`: interface, contracts, services, analysis, persistence, and presentation.
- `assets/`: icon, translations, themes, fonts, and local cartography.
- `docs/`: architecture, methodology, supported formats, and manuals.
- `scripts/`: installation, launch, test, and synthetic-scenario generators.
- `tests/`: automated tests; data tests use synthetic fixtures.
- `demo-data/`: reduced synthetic practice data.
- `LICENSES/`: licenses and third-party notices.

Key documents: [Spanish installation](docs/es/INSTALLATION.md) ([PDF](docs/pdf/Manual_Instalacion_ES.pdf)), [English installation](docs/en/INSTALLATION.md) ([PDF](docs/pdf/Manual_Instalacion_EN.pdf)), [Spanish user manual](docs/es/USER_MANUAL.md) ([PDF](docs/pdf/Manual_Usuario_ES.pdf)), [English user manual](docs/en/USER_MANUAL.md) ([PDF](docs/pdf/Manual_Usuario_EN.pdf)), [visual guide PDF](docs/pdf/Guia_Visual_Elowen.pdf), [independent validation (ES)](docs/es/INDEPENDENT_VALIDATION.md) ([DOCX](docs/Protocolo_Validacion_Independiente.docx)), [academic submission status (ES)](docs/es/ACADEMIC_SUBMISSION_STATUS.md), [reduced synthetic dataset status](docs/SYNTHETIC_PUBLIC_DATASET.md), [public screenshots (ES)](docs/es/PUBLIC_SCREENSHOTS.md) ([inventory](docs/screenshots/INVENTARIO.csv)), [architecture](docs/ARCHITECTURE.md), [methodology](docs/FORENSIC_METHODOLOGY.md), [supported formats](docs/SUPPORTED_FORMATS.md), and [academic compliance](docs/ACADEMIC_COMPLIANCE.md).

### Limitations

- No validated adapter exists for the WhatsApp msgstore database, and encrypted database decryption is unsupported.
- Dates without a timezone remain timezone-free; ambiguous dates are not resolved by inference.
- Participants, numbers, metadata, and locations are observed or declared values, not authenticated identities, authorship, or physical presence.
- Evidence URLs are never opened or queried. Short map links are not resolved online.
- Viewers do not execute macros, formulas, scripts, objects, or external links. Limits may produce partial or explicit status results.
- The SHA-256 chain detects changes relative to recorded values; it is not a signature, authentication, or immutable storage.
- Supported codecs and media variants are limited to those documented in docs/SUPPORTED_FORMATS.md.

### Privacy

Processing is designed to remain local. Do not send evidence, messages, or metadata to external services. Use only documented synthetic fixtures for demonstrations. Do not store evidence or investigation databases in the repository, test folders, or synthetic output directories.

### License and distribution

The code and project-owned assets declare GPL-3.0-or-later within the [reported consent](PUBLICATION_CONSENT_RECORD.md). See [publication status](PUBLICATION_STATUS.md); third-party rights are not granted. The R5.4.5 portable distribution is reserved for internal use and private acceptance. Public binary redistribution remains blocked.

### Credits

Elowen uses Python, Qt/PySide6, and libraries whose notices are listed in THIRD_PARTY_NOTICES.md. The map uses local Natural Earth v5.1.2 data with provenance and license in assets/cartography/natural-earth-5.1.2/. DejaVu fonts include their notice in assets/fonts/. This README does not assign personal author names.
