# Arquitectura actual y transición R1

```text
main.py (composición de la aplicación)
  └── ApplicationContainer
      ├── gestores locales (casos, evidencia, auditoría, copias)
      ├── InvestigationContextStore (snapshot inmutable y revisión)
      └── OperationCoordinator (identidad, recursos, estado y cola acotada)
          └── QThreadPool
              └── páginas PySide6 (Dashboard / Cases / Evidence / Integrity /
                  Analysis / Intelligence / Reports / Audit)
                    ├── navegación estable por attachment_id
                    └── MultimediaNavigationService
                          └── MultimediaRepository (SQLite)
Core / servicios existentes
  CaseManager             │
  EvidenceManager ◄───────┤
  Integrity / WorkCopyManager
  AnalysisManager ── WhatsApp TXT/ZIP parsers
  IntelligenceEngine ─ ArtifactExtractor / MultimediaAnalyzer / PatternDetector
                    ├ CorrelationEngine / CommunicationAnalyzer / FindingsManager
                    └ vCard parser and verified contact correlation
  AuditManager ───────────┘
      │
SQLite + archivos preservados y copias de trabajo locales
```

R4.3 agrega `GeospatialService` y `GeospatialRepository` como una superficie de lectura del EIE seleccionado. Reutiliza artefactos `COORDINATE_TEXT`, `URL_TEXT` y `EXIF_GPS_COORDINATE`, verifica la procedencia del análisis antes/después y entrega contratos `GeospatialResult`/`GeospatialObservation`. La página `GeospatialPage` comparte el `InvestigationContextStore` y `OperationCoordinator`; su mapa Qt es completamente local y no contacta servidores. Véase `GEOSPATIAL_INTELLIGENCE.md`.

## Capas

- `elowen/ui`: PySide6, traducciones, temas, páginas y tareas asíncronas.
- `elowen/domain`: contratos inmutables/semánticos para contexto, canales, operaciones, multimedia y sumarios.
- `elowen/application`: composición de dependencias, contexto compartido, coordinación de operaciones y navegación multimedia.
- `elowen/infrastructure/repositories`: consultas SQLite críticas que ya se extrajeron de la navegación multimedia; las consultas restantes de presentación se migrarán por prioridad funcional en R2.
- `elowen/core`: casos, importación, hashes, auditoría, copias de trabajo y análisis TXT/ZIP.
- `elowen/analysis`: EIE determinista; extracción de artefactos, pipeline multimedia integrado en Python (PyAV/Pillow/ExifRead/NumPy/Matplotlib), reglas, correlación, comunicación, hallazgos y vCard.
- `elowen/database`: SQLite local y migraciones aditivas; la versión activa declarada por la línea base de este proyecto es v11. No se agregaron migraciones en R1.
- `elowen/parsers`: parser TXT y lector ZIP en memoria, con límites y rechazos de rutas inseguras.
- `elowen/ui/analysis_page.py`: flujo de selección/análisis y vistas de resultados; usa Matplotlib para gráficos de una ejecución seleccionada.
- `elowen/ui/intelligence_page.py`: análisis inteligente asíncrono, red participante-conversación, estadísticas, revisión/exportación de hallazgos, vista previa en memoria, reproducción local explícita vía QAudioSink y contactos vCard.
- `elowen/reports`: motor local PDF/HTML de diez secciones, manifiesto, anexos y verificación del paquete.
- `assets`: identidad botánica, iconos, estilos y catálogos JSON.

## Persistencia y trazabilidad

SQLite conserva casos, evidencias, eventos de auditoría, copias y resultados. La v5 es aditiva y cada resultado queda relacionado con caso, evidencia, copia, ejecución y fuente. Cada repetición obtiene un ID separado y la persistencia de resultados es transaccional. Una base existente sin registro de migraciones se trata como esquema legado y recibe pasos aditivos.

La v6 vincula cada ejecución EIE a un análisis completado y su evidencia. La v7 registra la versión del algoritmo del hash analítico. V2 identifica el contenido analítico canónico; IDs de ejecución y marcas de proceso permanecen ligados al resultado mediante SQLite y auditoría, pero no contaminan el hash reproducible. Los hallazgos conservan revisión, fuentes, evidencias e historial. La migración v10 incorpora `attachment_message_references` sin alterar registros anteriores; `attachments` representa miembros físicos y no filas por mención de mensaje.

La cadena vincula eventos con SHA-256. Un punto de control exportado incluye cantidad, cabecera y aviso de que no está firmado. Para resistencia ante un atacante que controle el archivo SQLite se necesitaría un anclaje externo o firma fuera del alcance de este bloque.

## Operaciones y contexto (R1)

`main.py` compone una única `ApplicationContainer`; `MainWindow` y las páginas comparten los mismos gestores, `InvestigationContextStore` y `OperationCoordinator`. El contexto es un snapshot tipado con revisión; al cambiar un identificador superior se invalidan sus selecciones dependientes salvo que una transición validada suministre el nuevo conjunto de forma atómica. Los trabajos guardan el contexto de inicio. `ForensicTaskRunner` queda como fachada de compatibilidad.

`OperationCoordinator` conserva identidad, transiciones UTC, canal y claves de recursos. La cola está acotada a ocho solicitudes, revalida precondiciones antes de iniciar y elimina solicitudes obsoletas. Recursos se liberan antes de notificar y de evaluar la cola. El canal `media_viewer` es serial; las demás operaciones solo se excluyen por recursos compartidos. Las señales históricas `succeeded/failed/finished` continúan disponibles para las páginas aún no migradas.

La selección/refresco de copias ya no inicia una verificación como efecto secundario. El investigador puede pedir una verificación explícita; `AnalysisManager.analyze()` mantiene la verificación obligatoria de evidencia y copia inmediatamente antes de leer la copia. Una vista previa bloqueada se registra como solicitud pendiente del coordinador y, al liberarse el recurso, revalida selección, caso/análisis/EIE, operador y procedencia antes de ejecutar. Cambios de selección cancelan esa solicitud. La ruta normal de navegación no requiere verificación UI previa.

## R1 GUI integration contracts

`MainWindow` now coordinates forensic pages through `get_context()`, `apply_context()`, `refresh_view()` and `context_changed`; it does not inspect page selectors, tables or private methods. Context propagation retains stable IDs and the shared context store invalidates dependent IDs when a parent selection changes.

Each page instance has its own operation owner. `OperationResult` carries operation ID, owner, type, key, context/revision, terminal state, payload and error. The result router checks owner before inspecting payload, reports an owned missing payload as a contract error, and is parented to the page so Qt disconnects it when that page is destroyed. `completed` is emitted after resource release. Legacy keyed signals remain available to external compatibility consumers; GUI pages use the typed result channel.

`TaskSubmission.reason_code` distinguishes idempotent duplicates, a different request using the viewer channel, busy resources, duplicate keys, a full queue and worker startup failure. Transition history normalizes optional fields, including `reason`, to one stable schema. The channel rejection retains `CHANNEL_BUSY_DIFFERENT_REQUEST`.

These integration changes await validation through the portable Windows CMD launcher. The previously reported 6/6 result covered only architecture and multimedia service tests, not the GUI integration.

## Hilos

Importación, integridad, análisis, EIE, multimedia e informes siguen ejecutándose fuera del hilo de interfaz mediante `QThreadPool`; los widgets reciben señales en el hilo Qt. El coordinador no se considera sandbox de seguridad y no ejecuta ni transporta contenido forense en sus diagnósticos.

## Límites

TXT soporta encabezados comunes Android/iOS y ZIP se inventaría en memoria. La multimedia se lee solo desde bytes en un ZIP de copia verificada y cada derivado queda unido al SHA-256 de origen y al SHA-256 de salida en SQLite v9. El EIE 1.3.0 reemplaza el sondeo mediante ejecutables por PyAV en proceso; los hashes históricos y sus versiones se conservan sin recálculo. Los detalles y límites comprobados están en `SUPPORTED_FORMATS.md`.

La arquitectura no invoca FFmpeg, FFprobe, ExifTool ni reproductores externos y no depende del PATH. La distribución prevista debe integrar runtime Python, PySide6/plugins, dependencias nativas y códecs validados, traducciones, recursos, plantillas y licencias. Antes de distribuir, debe completarse la auditoría de licencias de los binarios nativos PyAV/FFmpeg, en particular H.264/libx264. La reproducción se inicia únicamente a petición del investigador, tras reverificar procedencia y decodificar a PCM en memoria. EIE 1.4.0 registra análisis de señal dBFS con referencia digital explícita, tramos de baja amplitud como observaciones y similitud de imagen aHash candidata configurable; no son pruebas de edición, autoría ni identidad.

### Validación del Bloque E

La asociación de adjuntos conserva cada miembro físico una sola vez y persiste cada referencia por conversación/mensaje, con estado de coincidencia y cantidad de candidatos. La GUI sincroniza el caso activo entre módulos; el EIE v1.5.0 verifica la copia antes de devolver resultados nuevos o en caché. Las salidas multimedia llevan contadores del inventario completo y del alcance seleccionado. La suite no sustituye la comprobación manual con una exportación real ni valida dispositivos de audio/video.

## C.2.2: ruta de reproduccion multimedia

IntelligencePage pasa el ID del adjunto seleccionado al EIE; el motor relaciona ese ID con el analisis completado, reverifica la copia de trabajo y bytes ZIP por nombre/SHA-256 y decodifica con PyAV. La GUI valida SHA-256 de cada cuadro JPEG, convierte a QImage y representa la secuencia con PTS/time_base. Audio y video tienen sinks y ciclos de vida separados; la reproduccion audiovisual usa PCM y QAudioSink solo despues de una accion expresa. La asociacion ambigua a mensajes no reemplaza ni debilita la comprobacion del contenido.

## Referencias de procedencia por ocurrencia y contexto

El esquema v11 agrega offsets Unicode de inicio/fin, nombre normalizado y miembro ZIP resuelto a `attachment_message_references`; los valores previos permanecen y reciben defaults neutrales. Los offsets corresponden a índices de caracteres Python en el texto original del mensaje, no offsets de bytes. `source_reference_id`, `reference_id` y el ID físico del adjunto siguen separados para permitir varias ocurrencias y candidatos sin confundir la procedencia.

## Alcance de R0/R1 y validación pendiente

El inventario estático halló 22 puntos `execute()`/`executemany()` en módulos UI antes de esta transición; se movió la consulta de resultados multimedia seleccionados y el resolutor de navegación estable a `MultimediaRepository`. Las consultas de otras vistas y transformaciones `sqlite3.Row` permanecen como deuda explícita para R2. No se cambió el motor forense, el esquema, los hashes históricos ni los informes en esta intervención.

R0 guardó una copia fuente reproducible en `.elowen-r0-preservation/` (151 archivos de código, documentación, pruebas Python sintéticas y recursos permitidos; sin `.git`, entornos virtuales, bases, cachés, informes, evidencia, `workspace/` ni `datasets/`). La ejecución del proyecto/pytest no se realizó desde Codex: el flujo local disponible no ofrece el aislamiento sin red y límites de recursos exigidos por `AGENTS.md` y la revisión de seguridad. La validación automatizada queda pendiente de CMD usando `scripts\\run_tests.cmd`; no se afirma aprobación de R1 todavía.

## R1 follow-up: media independent of EIE and task lifecycle

`MultimediaService` resolves physical attachment inventory using case, evidence, work-copy, WhatsApp-analysis and attachment IDs. Before and after extracting a single exact ZIP member, it verifies preserved evidence and working-copy integrity, checks the member SHA-256 against the stored attachment hash, and returns a bounded in-memory derivative. Message-link ambiguity does not change the physical member identity. Image preview is available from the WhatsApp inventory without an EIE run; EIE remains the source of enriched metadata and derived analysis.

`QThreadPool`/`QRunnable` remains the single background execution mechanism. The coordinator retains each runnable through terminal signal handling and resource release, and emits typed `OperationResult` separately from typed admission (`TaskSubmission`). This is lifecycle hardening based on source inspection; it does not establish the cause of the earlier Qt timeout or imply a GIL defect. Queue tests should use bounded event-loop-aware waits and assert observable completion, stale-request discard and GUI update.

Terminal operation failures keep the machine-readable `error_code`, `reason_code`, `error_type` and original `error_message` separate. `OperationFailure` is the worker-to-coordinator payload; `OperationResult.operation_id` and its context carry correlation. Optional `error_details` is reserved for explicitly safe diagnostics. Legacy page failure signals retain a formatted `Type: message` string for compatibility, while typed consumers receive separate fields.

## Physical multimedia inventory and local presentation

`MultimediaRecord` is the shared typed contract for one physical ZIP member. It carries the attachment and validated case/evidence/work-copy/analysis IDs, a nullable EIE run ID, original member name, media type, physical availability, SHA-256/size, EIE processing status and a tuple of occurrence-level `AttachmentReference` records. The repository joins the completed analysis to the same case, evidence and work copy and excludes rows without a physical-member SHA-256; missing and omitted message references therefore cannot appear as fabricated files. Each reference retains its message, conversation, source reference/name, line span, literal matched member, match status and parser offsets.

The WhatsApp inventory is available before an EIE execution. EIE result rows add analytical metadata and warnings to the corresponding typed record but do not define physical availability. The GUI presents physical availability, EIE processing and local presentation/decode state separately. A selected image uses a bounded in-memory Pillow preview; selected audio/video is explicitly decoded by `MultimediaService` through PyAV from the exact member whose SHA-256 matches the persisted inventory. The service rechecks preserved evidence and the work copy before and after access, and successful image/audio/video actions are written to the local audit chain without message text. Merely navigating to audio/video never starts playback; physical output remains dependent on a user play action and Windows device validation.

GUI regressions use `apply_context()` with persisted IDs and exercise an embedded `IntelligencePage` in `MainWindow`, not fabricated combo entries. A queued preview is tested across a change to another persisted case/analysis. These source changes are not accepted until the focused GUI/architecture/service selection and full portable test suite pass in the approved isolated environment and are then independently confirmed from Windows CMD.

## Asynchronous error delivery and media audit

`MultimediaService` writes image-preview, audio-decode and video-decode events through `EvidenceManager.audit.append_event()` in a SQLite write transaction. The event records the declared actor, case/evidence/analysis/work-copy/attachment IDs, source SHA-256 and bounded technical metadata. It never stores source bytes or message text. Successful completion is returned only after the audited write commits; a failure to audit fails the operation rather than silently reporting success.

Page handlers for asynchronous work keep an in-page status summary and use an owned modeless notice with expandable technical details. They do not call modal `QMessageBox.exec()`/static warning dialogs in the result-consumer path. Synchronous dialogs for choices or explicit user actions remain. In `_on_finished()`, the coordinator records the terminal state and releases active resources before it emits completion to page consumers. A consumer-side modal had delayed result handling after a media-service exception; source inspection does not show a coordinator deadlock. Automated error-path and audit-chain regressions were added but await isolated execution.

## Línea base y evolución controlada (01/12/2026)

La usuaria reporta 252/252 pruebas aprobadas desde Windows CMD (76,59 s, código 0), precedidas por una prueba de reproductor (1/1) y un conjunto focalizado (51/51). No son resultados ejecutados en esta sesión. Esta versión se conserva como línea base; R4 (aceptación física) y R5 (distribución) son trabajo pendiente. R4 usa solo ZIP sintéticos; ver `R4_ACCEPTANCE.md`. PyInstaller `onedir` queda como candidato sin `.spec` ni build; ver `R5_DISTRIBUTION_PLAN.md`.

## Espacio multimedia R4 (01/12/2026)

La pestaña Multimedia reutiliza `IntelligencePage`, `MultimediaService`, `MultimediaRepository`, el `OperationCoordinator` compartido y el inventario de `attachment_id` estable. No se crea otro contexto de caso ni otro motor de decodificación. Al seleccionar la pestaña, se ocultan el formulario de configuración EIE y el título genérico; se conserva el actor y el estado de operación, y se prioriza el espacio de medios.

La disposición emplea `QSplitter` horizontal para inventario/propiedades frente al visor, y otro vertical para inventario frente a propiedades. `QStackedWidget` presenta un visor específico por tipo; búsqueda y filtros afectan solo la visibilidad de filas, no los registros. Los IDs de adjunto continúan en `Qt.UserRole`. Al filtrar la fila seleccionada se invalida la selección para impedir acciones sobre contenido oculto.

`MultimediaService.preview_image()` genera un resultado estructurado `ImagePreviewResult` a partir de bytes leídos de una copia verificada, con hash fuente, hash de derivado, formato detectado, dimensiones, advertencias y limitaciones. `decode_audio()` retorna `AudioPlaybackResult` con procedencia, PCM, tasa, canales, formato y duración. Ambos se convierten a diccionarios de transporte para mantener compatibilidad con `TaskRunner`. El consumidor verifica que el contexto/ID sigan seleccionados, copia `QImage` antes de convertir a `QPixmap` y actualiza propiedades. La terminación de una operación ya no borra el pixmap del mismo adjunto.

La salida independiente de audio intenta primero PCM s16/48 kHz/estéreo, igual al formato de la ruta de video ya confirmada por la usuaria, y luego negocia formatos soportados por el dispositivo. El buffer, `QByteArray`, `QBuffer` y `QAudioSink` permanecen bajo control de la página durante la reproducción. La forma de onda se dibuja desde muestras decodificadas. Esta decisión requiere validación física de Opus y los demás formatos; no confirma salida audible.

No se cambiaron hashes analíticos, resultados persistidos, versiones EIE ni historial. El formato detectado después de una decodificación actualiza solo la presentación en memoria. El motor de fotogramas y sincronización de video sigue intacto. Ver `MULTIMEDIA_ENGINE.md` y `R4_ACCEPTANCE.md`.
# Forensic Studio R4 — integración GUI (02/12/2026)

La página de Inteligencia alberga el espacio multimedia con inventario, visor e inspector en un `QSplitter`; un divisor vertical expone referencias, cronología y hallazgos relacionados. Los divisores y ciertos controles de presentación se conservan como preferencias locales. Las consultas de vínculos y hallazgos se resuelven desde el servicio/repositorio multimedia, no mediante inferencias visuales. La navegación a una comunicación pasa `conversation_id` y `message_id` estables a AnalysisPage.

El QLabel de video está aislado del scroll exterior y no aporta tamaño mínimo basado en cada pixmap, para que fotogramas verticales/horizontales no redimensionen la página. Se conserva la reproducción PyAV/Qt y no se cambió el motor. La ruta de imagen mantiene la acción expresa de vista previa segura; el panel de diagnóstico solo informa dimensiones y visibilidad del widget. Un tono de prueba sintético local puede ayudar a distinguir estado del dispositivo de decodificación de evidencia, pero Qt no confirma audibilidad.

La cabecera global lee el snapshot actual de `InvestigationContextStore`. La barra lateral puede plegarse y conserva tema/idioma. Los estilos usan tokens centralizados y reglas compartidas. Esta integración requiere la suite CMD y aceptación física antes de declararse validada; 264/264 fue el resultado independiente reportado para la línea anterior.

## Document Intelligence R4.2 — arquitectura añadida

`AnalysisManager` conserva una fila física/hash por miembro ZIP y `attachment_message_references` retiene ocurrencias, offsets, coincidencias exactas, faltantes y candidatos ambiguos. La extensión del clasificador/parsers cubre PDF, DOCX, XLSX, PPTX, TXT y CSV. Un TXT que se parsea como mensajes sigue como conversación; un `.txt` no parseable bajo otra ruta puede ser miembro DOCUMENT. Ningún nombre aproximado decide una referencia.

`DocumentService` usa `MultimediaService.read_verified_document_attachment()` para leer por IDs estables y comprobar evidencia/copia y SHA-256 antes/después. El inventario consulta metadatos persistidos y refrescarlo no abre payloads. La inspección es explícita, cooperativa y enrutada por el `OperationCoordinator`; el resultado se publica solo si owner, adjunto y `InvestigationContext`/revisión siguen vigentes. El payload entregado al visor vive temporalmente en memoria y el visor Qt muestra texto plano o raster QtPdf.

`DocumentsPage` se compone en `ApplicationContainer`/`MainWindow`, comparte contexto, caso activo, tema, idioma y coordinador. La navegación desde Conversaciones pasa IDs físicos y el contexto completo; múltiples adjuntos no seleccionan arbitrariamente uno. Las referencias de mensajes siguen navegables por IDs estables. No se modificaron EIE, `MultimediaService` audiovisual, decodificadores, geometría multimedia ni generadores PDF/HTML.

La migración v12 crea `document_analysis_results` sin borrar o actualizar filas existentes. Cada ejecución inserta una fila nueva limitada a 16 MiB de JSON y conserva hash, estado, versión y timestamp UTC. Auditoría agrega `DOCUMENT_ANALYSIS_PERSISTED`; los eventos no contienen contenido documental ni texto del mensaje. El esquema no guarda bytes de origen ni vistas raster.

Los puntos de extensión siguientes son los servicios/adaptadores documentales y `DocumentsPage`, sin cambiar parsers, contratos ni esquema de WhatsApp preexistentes más allá de clasificar los seis formatos. Los futuros lectores deben cumplir `DocumentLimits`, devolver estados explícitos y preservar IDs/hash. Los informes y EIE permanecen fuera del alcance actual.

## Cierre de implementación D4–D7 (08/12/2026)

La usuaria reporta 336/336, 19/19 documentales y 93/93 multimedia/interfaz para D0–D3; se registra como aceptación externa previa. D4–D7 incorporan cambios posteriores todavía pendientes de suite: visor/gráfica, actualización aditiva v12, persistencia documental, generador ZIP determinista y nuevas regresiones sintéticas. Ningún resultado anterior valida esos cambios nuevos. Ejecutar CMD focal y completo como se indica en `EXTENSIONS_PROGRESS.md`.
