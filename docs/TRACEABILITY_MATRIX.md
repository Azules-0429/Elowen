# Matriz de trazabilidad

“Implementado” corresponde a una operación comprobada mediante pruebas; una extensión aceptada por el importador no basta.

| Requisito | Implementación / evidencia | Estado |
|---|---|---|
| Gestión de casos | `core/case_manager.py`; `tests/test_case_manager.py` | Implementado |
| Preservación e inventario de evidencia | `core/evidence_manager.py`; pruebas sintéticas | Implementado |
| MD5, SHA-1, SHA-256 y copia de trabajo | `core/integrity.py`, `core/work_copy_manager.py` | Implementado |
| Validación previa al análisis | `core/analysis_manager.py`; prueba TXT E2E y rechazo de copia modificada | Implementado para TXT/ZIP |
| TXT Android/iOS, UTF-8/BOM, multilínea y Unicode | `parsers/whatsapp_txt.py`; pruebas parser | Implementado para formatos documentados |
| Fechas ambiguas/inválidas y sin zona implícita | parser TXT; pruebas de fechas | Implementado con límites documentados |
| Mensajes/dirección y remitentes observados | `analysis_manager.py`; parser/TXT E2E | Implementado; owner debe declararse para SENT/RECEIVED |
| Grupos | configuración declarada o inferencia limitada >2 remitentes; remitentes observados | Parcial; no confirma el tipo ni totalidad de miembros |
| Contactos identificados / agenda | `analysis/vcard_parser.py`, `IntelligenceEngine.import_vcard`; procedencia de línea/copia y comparación telefónica exacta/posible/ambigua | Implementado para vCard UTF-8 3.0/4.0; no se fusiona identidad |
| ZIP seguro | `parsers/whatsapp_zip.py`; pruebas ruta/colisión/límites | Implementado para límites documentados |
| Adjuntos | `analysis/multimedia_analyzer.py`, `analysis/media_pipeline.py`; Pillow/ExifRead/defusedxml, PyAV, límites, metadatos y derivados con SHA-256; reproducción PyAV→PCM→QAudioSink | C.2 implementado para fixtures sintéticos H.264/MP4, Opus/OGG, AAC/M4A, MP3, JPEG, PNG, WebP y GIF. Solo variantes indicadas en `SUPPORTED_FORMATS.md` validadas. |
| msgstore SQLite | detección de firma con rechazo explícito | Pendiente; sin adaptador WhatsApp validado, WAL/SHM |
| crypt12/14/15 | reconocimiento por extensión y rechazo, sin descifrado | Detección implementada; análisis pendiente |
| Ejecuciones, persistencia y procedencia | migraciones v5/v6/v7/v9; `AnalysisManager` + `IntelligenceEngine`; resultados EIE versionados, artefactos multimedia con hashes de origen/salida y repetición en procesos/semillas | Implementado para TXT/ZIP y multimedia validada por fixtures sintéticos; hashes históricos sin recalcular |
| Auditoría | ANALYSIS_STARTED/COMPLETED/FAILED con hash chain; E2E | Implementado; no equivale a firma/inmutabilidad |
| Conversaciones GUI | selección caso/evidencia/copia, análisis en QThread, tabla y filtros | Implementado |
| Contactos/grupos GUI | tabla de remitentes y tabla de grupos observados | Implementado para resultados extraídos |
| Multimedia GUI | tabla de formatos/estados, vista previa con procedencia e imagen, controles de audio con selección explícita y QAudioSink | Implementado para adjuntos multimedia procesados del ZIP de copia verificada; UI reproducible con fixture sintético |
| Cronología | tabla ordenada local/fecha original, filtros por texto/fecha/participante/conversación/dirección/adjunto | Implementado; normalización UTC no disponible cuando exportación no trae zona |
| Estadísticas/visuales | `communication_analyzer.py`, Matplotlib/NetworkX, heatmap, temporalidad local/UTC separada, filtros fecha/conversación | Implementado para la ejecución seleccionada |
| Red de comunicaciones | grafo bipartito participante-conversación con conteos/grado y explicación | Implementado; sin inferir relaciones directas entre miembros grupales |
| Artefactos y reglas | `artifact_extractor.py`, `pattern_detector.py`, `correlation_engine.py`; offsets/versiones/validación/fuentes | Implementado para reglas detalladas en `INTELLIGENCE_ENGINE.md` |
| Hallazgos | `FindingsManager`; candidatos/manuales, fuentes/evidencias, revisión/historial/exportación JSON/auditoría | Implementado; requiere validación profesional |
| EIE autónomo | `IntelligencePage`, `ForensicTaskRunner`; proceso local/progreso/cancelación por etapas/resumen | Implementado para una ejecución seleccionada |
| Integración especializada | PyAV, Pillow, ExifRead, defusedxml, NumPy, Matplotlib, Qt Multimedia/QAudioSink, NetworkX | Decodificación interna y local; sin ejecutables externos ni PATH. Empaquetado offline y auditoría de licencias siguen en E.1. |
| Datos demo sintéticos | generador TXT/ZIP/PNG/WAV/PDF/SQLite incompatible y manifiesto SHA | Implementado; video no generado |
| GUI bilingüe y temas | catálogos ES/EN y tema dinámico; pruebas de página | Implementado; revisión visual manual pendiente |
| Informe técnico automático de diez secciones | `elowen/reports/report_engine.py`, `ReportsPage`; PDF/HTML bilingües, alcance completo/parcial, selección de mensajes con procedencia, hallazgos, figuras numeradas, derivados multimedia con hash, anexos y manifiestos íntegros | Implementado D.1/C.2; verificación sintética de PDF/HTML y paquetes |

## Pruebas

Línea base confirmada independientemente por la usuaria desde Windows CMD: **157 pruebas aprobadas (100 %), 20,40 s, código 0**; corresponde al estado previo al Bloque D. Validación final del Bloque D desde Codex mediante el lanzador portable: **162 aprobadas, 0 fallidas, 28,13 s, código 0**, datos sintéticos y almacenamiento aislado. Se verifica extracción PDF y presencia HTML de las diez secciones, migración aditiva v8, estabilidad del digest analítico EIE y distinción de hashes de exportación, preservación/etiquetado V1, manifiestos, integridad y auditoría, detección de alteraciones y UI adaptable. La confirmación independiente CMD de la versión D queda pendiente.

Validación D.1 final desde Codex con `scripts\run_tests.cmd`: **165 aprobadas, 0 fallidas, 86,41 s, código 0** en el directorio único `elowen-codex-9dbc534678b34c7ab783ebee8fdbe2bb`, con almacenamiento de aplicación aislado. La suite agrega informes sintéticos bilingües y multiconversación, alcance EIE parcial, mensajes seleccionados y procedencia, tablas extensas con paginación, y consistencia/integridad del PDF/HTML/manifiestos. El paquete manual de alcance completo (2 conversaciones/48 mensajes) está listado con SHA-256 en `docs/PROJECT_STATUS.md`; su manifest verifica los 8 archivos. La revisión visual mediante render PDF Qt confirma portada botánica, legibilidad de tablas y gráficos; el fondo blanco y las protecciones de salto de página conservan figura y contenido juntos. La usuaria confirmó después D.1 desde CMD: 165 aprobadas en 66,80 s, código 0. La revisión en lector interactivo queda pendiente.


### Trazabilidad D.2

| Requisito | Implementación / evidencia | Estado |
|---|---|---|
| Icono e identidad de Windows | assets/icons/elowen.ico, elowen/ui/app_identity.py, main.py, MainWindow; recurso independiente del cwd, ICO alfa multirresolución, AUMID previo a QApplication | Implementado; prueba de estructura/carga QIcon aprobada; visualización real en taskbar/Alt+Tab pendiente de revisión de usuaria |
| Alcance y procedencia de advertencias/hallazgos del informe | IntelligenceEngine 1.2.0 filtra avisos por fuentes de conversación y no por fechas no atribuibles; FindingsManager persiste referencias verificadas; ReportEngine separa global/subconjunto y no duplica tabla en alcance total | Implementado con regresiones sintéticas; hashes históricos 1.1.0 preservados |

Validación D.2 mediante scripts\run_tests.cmd: 169 aprobadas, 0 fallidas, 42,21 s, código 0 con directorio temporal y ELOWEN_DATA_DIR aislados. Se probaron el ICO transparente/multirresolución y su carga QIcon, la llamada AUMID portable, la separación de avisos globales/subconjunto y la procedencia de hallazgos ambiguos. La usuaria confirma como línea base D.1 independiente 165/165 desde CMD en 66,80 s y PDF de diez páginas revisado; los cambios D.2 aún requieren su ejecución CMD independiente y comprobación visual del icono en el escritorio.

### C.2 — validación funcional multimedia

| Requisito | Implementación / evidencia | Estado |
|---|---|---|
| ZIP de demostración reproducible | `scripts/generate_synthetic_multimedia.cmd`, `elowen/utils/synthetic_multimedia.py`; imágenes, GPS/XMP/IPTC, H.264/Opus/WAV/AAC/MP3, chats individuales/grupales y casos límite | Implementado; el sidecar identifica contenido y metadatos sintéticos |
| Vista, zoom y fotogramas de video | `IntelligencePage` + decodificación PyAV acotada; play/pausa/posición/stop y exportación auditada | Prueba GUI Qt offscreen; reproducción audiovisual física no inferida |
| Audio local | PyAV→PCM→QAudioSink; no usa reproductor externo | Decodificación automatizada; salida física depende del equipo y requiere revisión manual |
| Alcance/procedencia de adjuntos | Asociación única a mensaje y líneas fuente; varias referencias quedan ambiguas; adjuntos leídos desde ZIP verificado | Regresión E2E sintética |
| Derivados del informe | `ReportEngine.list_multimedia_artifacts` y selector en `ReportsPage`; anexos/manifiesto enumeran los IDs incluidos | Regresión de generación y verificación de paquete |
| Herramientas externas | Inspección de código y regresión bloqueando invocación de procesos | Sin dependencia operativa de FFmpeg/FFprobe/ExifTool/VLC/PATH; paquete offline y licencias nativas pendientes de E.1 |

## Trazabilidad R4.3 — Geospatial Intelligence

| Requisito | Componente / regresión | Estado |
|---|---|---|
| Coordenadas textuales, URI `geo:` y enlaces Maps locales | `geospatial_engine.py`; `tests/test_geospatial_engine.py` | Implementación estática; validar formato/rango y parser en CMD |
| GPS EXIF y asociaciones con adjuntos | Artefactos EIE `EXIF_GPS_COORDINATE`, `GeospatialRepository`; hashes y `attachment_id` existentes | Implementación estática; exige miembro IMAGE legible y SHA-256 |
| Contexto y navegación estables | `GeospatialPage`, `MainWindow`, `InvestigationContextStore`; `tests/test_ui_geospatial.py` | Implementación estática; validar navegación de menú y rutas |
| Mapa offline, filtros, cronología e inspector | `OfflineMapView`, local Qt; prueba UI sintética | Implementación estática; revisión visual Windows pendiente |
| Integridad, cancelación, auditoría y obsolescencia | `GeospatialService`, `OperationCoordinator`, eventos `GEOSPATIAL_*` | Implementación estática; suite completa pendiente |
| Evidencia sintética reproducible | `synthetic_geospatial.py`, `scripts/generate_synthetic_geospatial.cmd` | Implementado; reproducibilidad/hash pendiente de ejecución autorizada |

Validación funcional C.2: `scripts\run_tests.cmd` completó **184 pruebas aprobadas, 0 fallidas, código 0** en 61,60 s (Python 3.12.15/pytest 9.2.0) con almacenamiento sintético aislado en `.pytest-tmp\elowen-codex-296c1af984b349339c6bea58b04a0021`. La regresión E2E verifica los formatos del ZIP demo, líneas/procedencia y agregación de participantes; adjuntos con referencias múltiples quedan ambiguos. La GUI offscreen valida estados del reproductor y selección de derivados, no salida física de audio/video. CMD interactivo normal, Windows limpio/offline y licencias nativas permanecen pendientes.

### C.2.1 — Advanced Multimedia Forensics

| Requisito | Implementación / prueba | Estado |
|---|---|---|
| Integridad de tablas y selección | `IntelligencePage._append_row`: inserción completa con sorting suspendido, IDs estables y limpieza/validación de respuestas asíncronas; regresión de ordenación | Aprobado en suite sintética |
| Navegación mensaje → multimedia | `AnalysisPage.open_multimedia_requested` y ruta MainWindow; referencias múltiples solicitan elección explícita | Aprobado en regresión GUI offscreen; selección ambigua no se resuelve automáticamente |
| Visor fotográfico | Zoom, ajuste a vista, rotación visual no destructiva; histogramas RGB/luminancia, EXIF/GPS/XMP/IPTC acotados, aHash 8×8 | Pruebas sintéticas Pillow y UI |
| Señal de audio | PyAV a mono s16 16 kHz, pico/RMS/clipping/dBFS y ventanas de baja amplitud; forma de onda/espectrograma; QAudioSink PCM configurable | Decodificación y lógica Qt probadas; salida física pendiente |
| Hallazgos multimedia | Reglas versionadas para duplicados, discrepancias, GPS, fecha EXIF/mensaje y similitud candidata con fuentes/limitaciones | Regresiones de detección y procedencia sintéticas |
| Video | PTS/time base, cuadros muestreados, galería, posición y exportación auditada | Probado; reproducción completa y sincronización de audio no implementadas |
| Reporte | Tablas PDF/HTML evitan series histogramas largas; annexes conserva metadata, selección, SHA-256 y fuentes | Regresión sintética de generación, paginación y paquete íntegro |

Validación C.2.1 final mediante `scripts\run_tests.cmd`: **196/196 aprobadas**, código 0, 152,99 s; ejecución Codex aislada. Qt offscreen no valida salida física. Windows CMD interactivo y empaquetado clean/offline no se declaran verificados.

| Reproduccion video C.2.2 | ID estable del adjunto + verificacion SHA/procedencia + PyAV todos los cuadros + QImage + reloj/seek/controles Qt; AAC convertido a PCM/QAudioSink dentro de limites | Regresion sintetica H.264/AAC y Qt offscreen; AMBIGUOUS_MATCH no bloquea bytes verificados. Reproduccion fisica de video pendiente en Windows |
| Propiedades y estados de multimedia | Arbol de propiedades ES/EN, advertencia de atribucion ambigua, progreso EIE 100 % al completar y Cancelar inactivo | Pruebas de regresion GUI Qt offscreen; salida fisica de audio reportada manualmente por usuaria |

Suite C.2.2: 201 pruebas aprobadas, 0 fallidas, 128,70 s, codigo 0 mediante el lanzador portable en entorno Codex; reproduccion fisica de video en Windows sigue pendiente.

### C.2.3 — calidad lingüística

| Requisito | Implementación / prueba | Estado |
|---|---|---|
| UTF-8 y calidad de catálogos | Catálogos ES/EN de interfaz e informes; prueba de paridad, placeholders, caracteres corruptos y referencias estáticas `tr()` | Cubierto por pruebas automatizadas sintéticas |
| Estados legibles | Etiquetas de informe para integridad, disponibilidad, análisis y revisión; se conservan códigos internos | Cubierto por regresiones de mapeo |
| Propiedades y unidades multimedia | Grupos localizados, procedencia y etiquetas; unidades de bytes, frecuencia, bitrate, duración, FPS y píxeles | Cubierto por prueba GUI offscreen |
| Texto Unicode de informe | Mensajes sintéticos seleccionados comprobados en HTML UTF-8 y PDF extraído con Qt PDF | Cubierto por prueba de paquete |
| Terminología | Glosario preferido ES/EN | Documentado en `docs/TERMINOLOGY_GLOSSARY.md` |
| Contenido original | Las pruebas y presentación conservan sin corrección el texto sintético/original almacenado | Sin transformación destructiva |
Validación final C.2.3: `scripts\run_tests.cmd`, **208/208 aprobadas, 0 fallidas, 162,38 s, código 0**; ejecución Codex con directorio único y datos aislados. La primera ejecución reveló tres expectativas de texto antiguas y fue seguida por una suite completa aprobada tras actualizarlas. No implica aprobación de interfaz/video físico en una sesión interactiva de Windows.

## Corrección puntual de identidad visual — 28/11/2026

- `main.py`, `elowen/ui/app_identity.py` y `assets/icons/elowen.ico` se compararon con `0b0bf04`; los dos módulos son idénticos al commit y el ICO coincide byte por byte (SHA-256 `c112495233c64e6a926e75ba964d4d2baaa6856300e2ff8cd46fd7b9ee6ac38f`). La inspección del repositorio no confirma una regresión del recurso ni del AppUserModelID.
- Se adelantó la asignación del icono de `QApplication`, se asigna el de `MainWindow` inmediatamente después de su inicialización y se evita el fallback silencioso a `QIcon()` cuando no se encuentran recursos botánicos. AGENTS.md ahora conserva estas condiciones y la identidad visual como requisito permanente.
- Regresión de icono/orden: 3 pruebas aprobadas. Suite completa: `scripts\run_tests.cmd`, **209 aprobadas, 0 fallidas, 163,60 s, código 0** (Python 3.12.15/pytest 9.2.0, Codex), directorio temporal `.pytest-tmp\elowen-codex-9e6b905a23734363b2e5347c238ff4d5`, datos aislados debajo.
- La GUI offscreen no puede distinguir caché de iconos, acceso mediante un acceso directo anclado o diferencias del método de lanzamiento, ni validar el icono visible en la barra de tareas. La comprobación visual interactiva de Windows queda pendiente; no se declara completada.

## Trazabilidad del Bloque E

| Tipo | Requisito / mejora | Implementación | Prueba automatizada | Validación manual | Limitación | Aceptación |
|---|---|---|---|---|---|---|
| Obligatorio | Un miembro físico no se duplica por mención en mensajes | `attachments` + `attachment_message_references`, migración v10 | `test_conversation_scoped_eie_keeps_media_with_multiple_message_references`; duplicados basenames | Recontar desde GUI para exportación permitida | Solo coincidencia literal; candidatos múltiples ambiguos | Automatizado sintético |
| Obligatorio | El EIE filtrado debe incluir multimedia del alcance seleccionado | Filtrado por referencias al ID estable de conversación | Regresión de alcance EIE y selección de ámbito en UI | Ejecutar conversación concreta desde GUI | Interpretación histórica requiere reanálisis para tener relaciones v10 | Automatizado sintético |
| Obligatorio | No devolver caché tras alterar la copia | Verificación de procedencia antes de lectura de caché; EIE 1.5.0 | `test_cached_eie_result_still_requires_verified_working_copy` | No necesaria para la causa; comprobar estados GUI | No autentica al investigador | Automatizado sintético |
| Obligatorio | PDF parcial coherente y sin tablas inmanejables | Referencias en tabla separada; resumen multimedia compacto, datos íntegros en anexos | `test_report_distinguishes_complete_analysis_and_partial_eie_scope_with_provenance` | Inspeccionar PDF/HTML generado | Fuente puede carecer de glifos para emoji en gráficos del host | Automatizado; inspección visual pendiente |
| Obligatorio | Un error en derivado de audio no debe simular éxito | Rango de escala estable para espectrograma silencioso | `test_silent_wav_remains_readable_and_produces_bounded_visualizations` | Escuchar/prueba dispositivo aparte | Offscreen no valida audio físico | Automatizado sintético |
| Obligatorio | Caso global coherente al navegar | Contexto compartido entre selectores forenses | `test_main_window_keeps_one_active_case_across_forensic_modules` | Cambiar casos en aplicación interactiva | Selecciones subordinadas solo se conservan cuando pertenecen al caso | Automatizado offscreen |
| Obligatorio | Resultados EIE siguen la conversación seleccionada | Seleccionar ejecución por análisis y `conversation_id`, refrescar al cambiar combo | `test_intelligence_page_selects_results_for_the_selected_conversation_scope` | Cambiar filtros/tabs durante ejecución | La operación se identifica por configuración registrada | Automatizado offscreen |
| Mejora | Variantes de marcador omitido ES/EN y nombre con espacios | Parser 1.1.0 y comparación literal de miembros | Pruebas parametrizadas ES/EN y nombre con espacios | Revisar exportación de prueba autorizada | Cobertura representativa, no universal | Automatizado sintético |
| Mejora | Conteos independientes físicos/referencias/proceso | `multimedia_inventory` en resumen EIE, GUI y reporte | Aserciones de inventario y reportes parciales | Comparar números visibles | Los ZIP históricos sin relación v10 requieren nueva ejecución para asociación por mensaje | Automatizado sintético |
| Mejora | Fixtures integrales A/B/C | `scripts\generate_e_validation_scenarios.cmd` | Ejecución real del lanzador y E2E sintético | Usar zips en GUI | Video sintético grande y emoji requieren inspección humana | Generación y E2E local |
| Obligatorio | Compatibilidad del ZIP auténtico del usuario | Prohibido acceso desde Codex | No se automatiza con evidencia real | Usuario repite validación local con una copia de trabajo verificada | No confirmar compatibilidad hasta resultado independiente | Pendiente manual |
| Obligatorio | Audio/video físico, DPI, tema, icono y Windows limpio | Recursos internos Qt; E.1 no iniciada | No afirmado por offscreen | Windows interactivo/limpio | E.1 y revisión visual aún pendientes | Pendiente manual |

Validacion final Bloque E en Codex: scripts\run_tests.cmd, 224/224 aprobadas, 0 fallidas, 176.70 s, codigo 0; directorio temporal y ELOWEN_DATA_DIR unicos y aislados. El paquete sintetico y la cadena de auditoria se verificaron. Esta ejecucion no sustituye la confirmacion independiente desde CMD normal ni la inspeccion visual interactiva; ver docs/E_VALIDATION_RESULTS.md.

## Trazabilidad: correcciones de auditoría independiente (30/11/2026)

| Hallazgo | Cambio/rastro | Verificación/estado |
|---|---|---|
| Contexto EIE podía cambiar silenciosamente | `IntelligencePage` conserva contexto pendiente y selecciona solo la ejecución compatible | E2E completo por ampliar; no ejecutado aquí |
| Selectores globales dejaban dependientes obsoletos | `MainWindow._apply_case_context` refresca cada página dependiente al sincronizar IDs | Regresión de selectores agregada; no ejecutada |
| Controles Unicode duplicaban referencias | Parser guarda spans; migración v11 y `AnalysisManager` conservan offsets, forma normalizada, miembro ZIP y occurrence ID | Regresión sintética agregada; no ejecutada |
| Falsos teléfonos/offsets keyword | Reglas de artefactos versionadas y mapeo casefold a texto original | Regresiones agregadas; no ejecutadas |
| Dirección inferida sin propietario observado | Selector usa participant ID; parser conserva UNKNOWN salvo propietario observado inequívoco | Regresiones agregadas; no ejecutadas |
| AUTO de fecha ignoraba MDY | Parser 1.2.0 distingue MDY/DMY/ambiguo/inválido sin inventar zona horaria | Regresión agregada; no ejecutada |
| Códigos sin traducir | Catálogos ES/EN ampliados; Analysis traduce dirección, tipo, disponibilidad y multimedia | Suite de catálogos pendiente |
| PDF Base14 no cubre Unicode | DejaVu Sans incrustada; glifos ausentes marcados U+; originales preservados en annexes.json | Helper probado por código de regresión, sin ejecución; render e inspección visual pendientes |

## Trazabilidad de ocho regresiones reportadas en Windows (01/12/2026)

| Prueba | Causa / corrección | Ajuste de contrato | Estado real |
|---|---|---|---|
| `test_intelligence_page_selects_results_for_the_selected_conversation_scope` | Selección EIE contextual no persistida; se persiste por hash del contexto y se restaura solo si el run sigue compatible | Selección explícita + reapertura, 4 medios, red y tabla | Pendiente de ejecutar |
| `test_format_control_filename_occurrences_preserve_raw_offsets_and_single_member` | Span parser con Cf y match literal sanitizado tenían comienzos distintos; unión solo de detecciones solapadas equivalentes | Mantener cada ocurrencia/offset; cubrir LRM/RLM/FEFF/bidi | Pendiente de ejecutar |
| `test_conversation_scoped_eie_keeps_media_with_multiple_message_references` | Se confundió AVAILABLE físico con cantidad de referencias | Archivo AVAILABLE y 2 relaciones exactas verificadas | Pendiente de ejecutar |
| `test_video_playback_accepts_multiple_exact_message_references_after_provenance_verifies` | Dos menciones exactas del mismo video se llamaron ambiguas | Comprueba 2 refs exactas, bytes y procedencia con nombre físico AVAILABLE | Pendiente de ejecutar |
| `test_synthetic_zip_runs_through_parser_eie_with_media_provenance_and_findings` | Se infirió ambigüedad desde múltiples chats para un solo miembro | Comprueba un miembro AVAILABLE, refs por occurrence y filtro de un chat | Pendiente de ejecutar |
| `test_zip_references_with_spaces_are_exactly_associated_without_fuzzy_matching` | Campo original se esperaba incorrectamente casefolded | Aserciones separadas para original, nombre normalizado y miembro ZIP | Pendiente de ejecutar |
| `test_perceptual_image_rule_threshold_is_bounded_and_versioned` | Expectativa obsoleta 1.5/1.6; nueva semántica canónica requiere versión actualizada | EIE 1.7.0, regla ambigua 1.1; conservar límites e historial | Pendiente de ejecutar |
| `test_spanish_unicode_in_selected_original_messages_survives_html_and_pdf` | El marcador puede contener line wraps o no ser necesario si el glifo sí existe | Rama de prueba guiada por cobertura de glifo, texto PDF normalizado, original HTML/anexo intactos | Pendiente; PDF no inspeccionado visualmente |

Último resultado real informado por la usuaria antes de los cambios: 226/234, 8 fallidas, 76.37 s, código 1. No se reportan pruebas aprobadas para esta corrección hasta recibir un resultado de ejecución.

Contrato actualizado para EIE 1.7.0: estado físico y estado de relación no son intercambiables. Las relaciones por ocurrencia determinan alcance de conversación/fecha, conteos exactos/ambiguos y reglas de hallazgos. Un nuevo run solo se restaura desde preferencias si su contexto completo coincide y el ID sigue resolviendo a una ejecución COMPLETED.

## Fase 0 — navegación desde análisis a Multimedia (01/12/2026)

La causa de la contención en el código fue el inicio de `verify_work_copy()` durante la selección/refresco de copias. El resultado anterior de 237/236/1 no demuestra si esa verificación fue la única causa del retraso de 15 s; las regresiones actualizadas deben medir la ruta bajo CMD.

| Requisito | Implementación / regresión | Estado |
|---|---|---|
| Composición central | `main.py`, `application/container.py`; gestores existentes inicializados una vez e inyectados a páginas | Implementado en fuente; pendiente de ejecución |
| Contexto tipado | `domain/contracts.py`, `application/investigation_context.py`; revisión y cascada de invalidación con cambio atómico | Pruebas añadidas; pendiente de ejecución |
| Coordinador | `application/operation_coordinator.py`; ID, contexto, canal, recursos, cola de máximo 8, cancelación de cola y condición al iniciar | Implementado; pendiente de prueba determinista |
| Navegación multimedia crítica | `MultimediaRepository` + `MultimediaNavigationService`; la UI resuelve mediante IDs estables, sin SQL de navegación en la página | Implementado en fuente; otras consultas UI quedan para R2 |
| Refresh de copias | `refresh_copies()` no inicia trabajo. Acción explícita opcional para verificar; el servicio `AnalysisManager` mantiene la comprobación de integridad previa | Regresión modificada; pendiente de ejecución |
| Preview sin contención innecesaria | Refresh ya no reserva `work_copy:<id>`; la preview inicia normal. Una contención real se guarda en el coordinador y vuelve a validar contexto/selección/procedencia | Pruebas normal/cola/QPixmap y descarte añadidas o actualizadas; pendientes de CMD |
| Línea base y aceptación | 237 pruebas previas, 236 aprobadas y 1 fallida según CMD; no es resultado del estado actual | R1 sigue pendiente. Ejecutar focal y suite `scripts\\run_tests.cmd` desde Windows CMD; no se afirma aceptación |

### R1 follow-up traceability

| Requirement | Implementation / regression | Current status |
|---|---|---|
| Public page context contract | All forensic pages expose `get_context`, `apply_context`, `refresh_view`, `context_changed`; MainWindow uses these methods only | Implemented in source; startup/regression execution pending |
| Owned operation delivery | Per-instance owner IDs; result router checks owner before payload and reports an owned missing payload; QObject router lifetime follows its page | Implemented; typed result regression added, not run |
| Stable admission/history reasons | Enum reason codes distinguish channel/resource/key/queue/start failures; transition fields, including `reason`, are normalized | Implemented in source; reason/history regressions pending execution |
| Qt wait contract | `_wait_for_signal` receives the actual runner signal; `QSignalSpy` remains the observation/predicate object | Call sites corrected; pending execution |
| Pending media preview provenance | Queue regression uses a synthetic ZIP, persisted evidence, working copy, WhatsApp analysis and real attachment resolver | Reworked; not run |

| Requirement | Implementation / regression | Current status |
|---|---|---|
| Typed operation admission and completion | `OperationAdmissionStatus`, `TaskSubmission`, `OperationResult`; coordinator releases resources before terminal notification | Implemented in source; tests not run in this session |
| Typed operation failure details | `OperationFailure` and `OperationResult` preserve code, exception type, original message, optional details, operation ID and context; legacy signals remain formatted | Implemented in source; focused regression added, execution pending |
| Original WhatsApp message preservation in media navigation | `messages.text_original` queried by stable message ID and compared to the exact synthetic fixture text | Regression corrected; execution pending |
| Video frame presentation with valid provenance context | Frame bytes remain SHA-256 checked; current selection/context and inventory SHA must match before gallery presentation; message-link ambiguity is read from occurrence references and does not replace physical availability | Regression fixture corrected; execution pending |
| Lightweight synthetic generator help | Multimedia generator import occurs after argparse handles `--help`; real CMD launcher regression retained without loosening timeout | Implemented in source; execution pending |
| Ambiguous message association with readable physical video | Persisted synthetic ZIP has two same-basename video members; each physical row remains `AVAILABLE`, references are `AMBIGUOUS_MATCH`, selection is by stable attachment ID and decoding verifies the exact member hash | End-to-end GUI/service regression added; execution pending |
| Video controls and audited frame export | Real synthetic evidence, verified work copy, analysis and EIE run flow through PyAV service decode, gallery, play/pause/seek/stop and audited PNG export | End-to-end regression added; execution pending |
| Argparse help interpolation | Help avoids literal `%USERPROFILE%` formatting token; imports of PyAV/NumPy/Pillow remain deferred past argument parsing | Real CMD and import-guard regressions retained; execution pending |
| Reliable Qt runnable lifecycle and pending work | `QThreadPool` remains the sole executor; runnable retained through finished callback; event-loop-aware bounded regression waits | Implemented in source; Qt behavior awaits approved execution |
| Physical media access without EIE | `MultimediaService` and repository resolve by case/evidence/copy/analysis/attachment ID, verify both hashes before/after, read exact SHA-matched ZIP member | Service integration regression added; not run |
| Image preview in GUI without EIE | Standalone inventory display and image preview task; EIE remains optional enrichment | GUI integration regression added; not run |
| History, provenance and original preservation | No schema, historical result, EIE hash, report, or evidence bytes are rewritten; access re-verifies preserved evidence and working copy | Static inspection only |
| Audio/video service without EIE | Synthetic service regression builds a WhatsApp export and calls PyAV-backed `decode_audio` for Opus/OGG, WAV, AAC/M4A and MP3, plus `decode_video` for H.264/MP4 | Added; execution pending |

## R1 independent inventory and GUI integration follow-up (01/12/2026)

| Requirement | Implementation / regression | Current status |
|---|---|---|
| Persisted UI context | GUI tests use `apply_context()` with real case, evidence, work-copy and completed WhatsApp-analysis IDs; one no-EIE image case runs through the `MainWindow` embedded page and isolated `ApplicationContainer` | Added; not executed in this environment |
| Uniform inventory contract | `MultimediaRecord` includes stable attachment/case/evidence/copy/analysis IDs, nullable run ID, member type/name/availability/hash/size/processing status and typed references; joined repository rows enforce their persisted relationship | Implemented in source; service contract regression added; not run |
| Physical inventory separation | Inventory query excludes missing reference rows lacking a physical-member SHA-256; source/message occurrences remain attached through `AttachmentReference` | Implemented; synthetic assertions added; not run |
| EIE versus presentation state | EIE result enrichment reads the typed base inventory; GUI exposes EIE processing separately from local image preview/audio/video decode state | Implemented in source; not run |
| Independent image/audio/video access | Image preview, Opus/WAV/AAC/MP3 decode and H.264 frame decode use `MultimediaService`, with evidence/copy verification and exact member hash checks; success operations are audit-recorded | Existing service regressions plus GUI route/control regressions; not run; hardware playback pending |
| Message navigation without EIE | Selected synthetic message routes by stable `attachment_id` to the embedded multimedia inventory and real image preview while original message remains stored | Updated regression; not run |
| Stale pending request | Queued preview now changes from one valid persisted context to another; assertions retain the discard/no-stale-preview requirement | Updated regression; not run |
| Translation parity | `common.unknown`, inventory/property groups, EIE processing state and local presentation states exist in both ES and EN catalogs | Source review only; catalog check awaits focal suite |

The user-reported pre-change focused outcome was 38/42 (4 failed), 15.20 seconds, exit 1. No current approval is inferred from editing or static review.

## Multimedia audit and asynchronous error handling (01/12/2026)

| Requirement | Implementation / regression | Current status |
|---|---|---|
| Audit API imports and transaction | `MultimediaService` imports `closing` and `get_connection`; `_record_media_action()` writes through `evidence.audit.append_event()` in one transaction | Source corrected; tests not run |
| Complete media event provenance | Image/audio/video events include actor, case/evidence/analysis/work-copy/attachment identifiers, source SHA-256 and bounded technical data, without bytes or message text | Synthetic field and chain assertions added; not run |
| Nonblocking asynchronous errors | Shared modeless diagnostic with technical details is used by Evidence, Analysis, Intelligence and Reports completion handlers; Audit page already reports to its status label | Source reviewed; regression not run |
| Coordinator completion | `_on_finished()` records terminal state and releases resources before emitting completion; no coordinator redesign | Static inspection only |
| Failure recovery | Synthetic media exception checks FAILED state, owner, visible detail, released resource, unchanged inventory and a successful retry | Added; not run |

The user-reported pre-fix service result was 4/7 (3 failures), 4.15 seconds, exit 1. No current test result is claimed. No project static analyzer was configured or found in the virtual environment, so the changed production references were manually reviewed without installing tools.

## Línea base R4/R5 (01/12/2026)

| Requisito | Evidencia actual | Estado | Pendiente |
|---|---|---|---|
| Regresión automatizada | Usuaria reporta test de reproductor 1/1 (3,22 s), foco 51/51 (23,44 s) y suite 252/252 (76,59 s), todos con código 0 desde CMD | Validación automatizada independiente reportada; no reproducida en Codex | Preservar esta línea base y registrar futuras ejecuciones por separado |
| Aceptación física GUI | Procedimiento sintético `docs/R4_ACCEPTANCE.md`; fixture MP4 H.264/AAC de 4/39 s añadido | Pendiente; generador nuevo no ejecutado/validado en esta sesión | Generación, reproducción física, controles y observación manual de sincronía |
| Distribución Windows x64 | Propuesta PyInstaller onedir en `docs/R5_DISTRIBUTION_PLAN.md` | No construida ni probada | Runtime/DLL/plugins/recursos/licencias y máquina limpia offline |
| Persistencia autónoma de datos | `ELOWEN_DATA_DIR` permite ruta explícita; fallback actual bajo `workspace/` | Parcial | Selección de ruta de usuario e instalación sin migración automática |
## R4 multimedia workspace follow-up (01/12/2026)

| Requisito | Implementación/regresión | Estado |
|---|---|---|
| Imagen visible tras resultado asíncrono | `IntelligencePage._media_selection_changed()` conserva pixmap si coincide el `attachment_id`; regresión de preview GUI comprueba pixmap asignado al QLabel después del fin de tarea y cambio de actor | Corregido en código; prueba añadida, no ejecutada |
| Procedencia de vista previa | `ImagePreviewResult` lleva IDs del caso/evidencia/copia/análisis/adjunto, SHA-256 fuente/derivado, formato, dimensiones, avisos y límites; `MultimediaService` conserva validaciones antes/después | Revisado estáticamente; suite pendiente |
| Audio independiente | `AudioPlaybackResult` transmite PCM y contexto; negociación prueba primero s16/48 kHz/estéreo si el dispositivo lo admite, con fallback validado | Regresión de negociación añadida; falta reproducción física independiente |
| Forma de onda | Dibujo desde PCM decodificado, limitado a 240 bins; estados pendientes/no disponible traducidos | Implementado; no validado visual ni físicamente |
| Estación Multimedia | Inventario, filtros, propiedades agrupadas y visores por tipo en `QSplitter`/`QStackedWidget`; formulario EIE se oculta solo en la pestaña multimedia | Implementado; requiere inspección de resoluciones y temas |
| EIE, contexto y video | Reutiliza el contexto/repositorio/servicio existentes; formatos derivados actualizan solo vista en memoria; decodificador y sincronización de video no se reemplazaron | Revisión estática; falta suite y no regresión física |
| Línea base 252 | Resultado independiente anterior reportado por la usuaria | Histórico del árbol previo; no atribuirlo a esta modificación |
# Actualización R4 — Forensic Studio (02/12/2026)

| Necesidad | Implementación actual | Evidencia automatizada añadida | Estado externo |
|---|---|---|---|
| Inventario/visor/inspector adaptables | Splitter horizontal de tres paneles y splitter vertical con pestañas de contexto; preferencias locales | Geometría del video y paneles del espacio multimedia | Pendiente CMD y revisión visual en Windows |
| Reproducción de video no debe redimensionar la página | QLabel de video sin tamaño mínimo acumulativo y política de tamaño `Ignored`; página multimedia sin scroll exterior | Reproducción y geometría estable ante distintos aspectos | Pendiente CMD y revisión física |
| Referencias de adjuntos trazables | Datos por ocurrencia y navegación por IDs estables, con fuente/líneas y mensaje | Servicio multimedia + pruebas UI | Pendiente suite CMD |
| Falla física de vista previa de imagen | Diagnóstico GUI de tamaño/visibilidad; vista previa sigue siendo acción explícita | Estados de visibilidad/imagen en UI | Causa física no determinada; pendiente Windows |
| Falla de audio independiente | Diagnóstico de Qt y señal sintética local opcional | Estado/control de prueba sin datos de evidencia | Causa física no determinada; requiere escucha independiente |
| Estilo consistente | Tokens compartidos, stylesheet central, traducciones de controles nuevos | Catálogos ES/EN y pruebas de UI existentes ampliadas | Pendiente CMD y revisión de tema claro/oscuro |

Las 264 pruebas aprobadas corresponden a una validación CMD reportada por la usuaria antes de este cambio; no se atribuyen al árbol actual.

## Trazabilidad R4.2 — Document Intelligence

| Requisito | Componente / prueba incorporada | Estado al 08/12/2026 |
|---|---|---|
| Inventario físico seis formatos y referencias | clasificador/parser WhatsApp, `MultimediaRepository`, `DocumentService`; `tests/test_document_archive.py` | Implementado estáticamente; ejecutar regresión focal y suite |
| PDF/DOCX/XLSX/PPTX/TXT/CSV | extractores locales y `DocumentsPage`; `tests/test_document_formats.py`, `tests/test_document_archive.py` | D0–D3 aceptadas por resultado externo de la usuaria; extensión PPTX corregida. Los nuevos casos D6 aún no ejecutados |
| Visor QtPdf y textos sin contenido activo | `DocumentsPage`, `render_pdf_page`; `tests/test_ui_documents.py` | Implementado; test Qt offscreen pendiente. No acredita un escritorio Windows |
| Conversaciones → Documentos y referencias | `AnalysisPage.open_documents_requested`, IDs de adjunto, `MainWindow.open_documents_from_message` | Implementado; regresión UI focal pendiente |
| Contexto, cancelación y resultados obsoletos | `DocumentService`, `OperationCoordinator`, `InvestigationContextStore` | Implementado; revalidar D1 y suites Qt posteriores |
| Persistencia histórica y auditoría | migración aditiva v12, `DocumentRepository`, `DOCUMENT_ANALYSIS_PERSISTED`; test append-only | Implementado; integridad de migración/SQLite pendiente de ejecución |
| ZIP reproducible y adversidades sintéticas | `scripts/generate_synthetic_documents.cmd`, `tests/test_document_archive.py` | Incorporado; el ZIP y sus hashes no se generaron en esta sesión |
| Límites, licencias y límites académicos | `SUPPORTED_FORMATS.md`, `ARCHITECTURE.md`, `THIRD_PARTY_LICENSES.md` | Documentados desde fuentes locales; revisar wheel final antes de distribuir |

La usuaria confirmó la línea anterior D0–D3 en CMD: 336/336, 19/19 documentales y 93/93 multimedia/gráficas. Esta nueva unidad no se marca aprobada hasta validar los cambios añadidos desde entonces.
