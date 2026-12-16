# Metodología de análisis local

1. Registrar el caso e importar la evidencia mediante los gestores existentes. La importación registra MD5, SHA-1 y SHA-256 y conserva el archivo gestionado.
2. Verificar la copia preservada antes del análisis. Crear o seleccionar una copia de trabajo asociada al mismo caso y evidencia; verificar sus tres hashes contra ambas referencias.
3. Detectar TXT/ZIP por extensión para elegir parser y detectar SQLite por firma. Formatos no implementados se rechazan y generan registro de análisis fallido; los respaldos crypt12/14/15 no se descifran.
4. Registrar `ANALYSIS_STARTED` en la cadena auditada sin almacenar cuerpos de mensajes. Leer únicamente la copia de trabajo. ZIP se lee en memoria con límites.
5. Extraer mensajes, remitentes observados, adjuntos y advertencias conservando literal, rango de línea/bytes, fecha fuente, dirección y base de clasificación. No establecer una zona horaria ausente.
6. Volver a verificar hashes y metadatos de la copia de trabajo. Si cambia durante el análisis, descartar el resultado como válido.
7. Escribir una ejecución y todos sus resultados en una transacción SQLite. Registrar `ANALYSIS_COMPLETED` en la misma transacción. Cada repetición genera un ID nuevo y no mezcla resultados.
8. Ante error, marcar la ejecución `FAILED` y añadir `ANALYSIS_FAILED`; el evento no contiene texto de conversaciones.

El botón de procedencia vuelve a comprobar hashes de evidencia y copia, el SHA-256 de cada TXT interno, el contenedor ZIP y los adjuntos disponibles. El resultado y el resumen de verificaciones se registran como `ANALYSIS_PROVENANCE_VERIFIED`; un desajuste se reporta como advertencia y los resultados no deben tratarse como verificados.

Los hashes y la cadena de auditoría permiten detectar alteraciones respecto a las referencias registradas, pero no son una firma digital ni ofrecen almacenamiento inmutable. La identidad declarada del operador tampoco autentica a una persona. Las fechas locales sin zona no se convierten a UTC salvo que el investigador declare una zona IANA; las horas locales ambiguas/inexistentes por DST quedan sin UTC. El análisis de exportaciones TXT/ZIP no demuestra por sí solo que la exportación sea completa ni que los alias observados correspondan a personas identificadas.

Los gráficos describen frecuencias observadas de una ejecución seleccionada; no determinan por sí solos conducta ilícita, intención o identidad. La inspección de archivos multimedia activos queda fuera del flujo automatizado actual.

## Inteligencia local (Bloque C)

1. Seleccionar en `Intelligent Analysis` exactamente una ejecución TXT/ZIP completada y un investigador declarado. Opcionalmente acotar conversaciones/fechas locales, reglas, palabras clave y umbral temporal.
2. Volver a verificar evidencia preservada, copia de trabajo y hashes de fuentes. Leer mensajes y adjuntos del ZIP de trabajo cuyo nombre y SHA-256 coincidan con los registros.
3. Extraer coincidencias textuales con offsets Unicode; conservar original, forma normalizada y estado de validación. No visitar enlaces ni consultar servicios remotos.
4. Decodificar desde bytes en memoria las imágenes con límites de tamaño/píxeles y audio/video con PyAV. La firma y extensión se reportan por separado; se registran los codecs/streams efectivamente decodificados. No se invocan ejecutables externos. EXIF/GPS/XMP/IPTC son metadatos declarados y no autenticados.
5. Crear derivados acotados de imágenes, fotogramas y señales. Cada salida queda vinculada al SHA-256 del adjunto fuente y recibe SHA-256 propio. Se verifican ambos antes de guardarlos o incluirlos en informes.
5. Aplicar solo reglas activas y con versión/configuración persistidas. Las concentraciones temporales usan hora local normalizada y umbral declarado; fecha local y UTC se muestran separadas.
6. Correlacionar valores exactos y SHA-256 solo en el mismo caso. La procedencia de cada análisis anterior se vuelve a verificar; fuentes no verificadas no participan.
7. Construir red bipartita de participante observado a conversación. No crear aristas directas entre integrantes de grupos.
8. Persistir artefactos, multimedia, estadísticas y hallazgos candidatos transaccionalmente; registrar auditoría sin texto de mensajes. Repetir idéntica configuración reutiliza el resultado existente.
9. El investigador puede editar la interpretación, revisar, confirmar o rechazar candidatos. Confirmado significa validación de la observación técnica, no prueba de identidad o culpabilidad.

Los formatos, algoritmos y límites de EIE están en `INTELLIGENCE_ENGINE.md`. La importación vCard está separada y exige evidencia VCF más copia de trabajo verificada; las correlaciones telefónicas exactas/posibles/ambiguas no fusionan identidades.

### C.2.1 — lectura e interpretación multimedia

Para una ejecución EIE, volver a validar la procedencia de la copia, comprobar los bytes de cada adjunto con el SHA-256 asociado y decodificar localmente mediante las bibliotecas integradas. La salida conserva en campos separados lo declarado (por ejemplo EXIF), lo calculado (histogramas, aHash, RMS/dBFS, espectrogramas), las coincidencias candidatas y las limitaciones. Las coordenadas EXIF y fechas se vinculan al adjunto y al mensaje solo si la asociación está registrada; no se autentican. Si se comparan fechas EXIF y de mensaje se presentan los valores originales y no se asigna zona horaria ausente.

Una coincidencia perceptual usa aHash 8×8 y distancia Hamming configurable; no demuestra que dos archivos provengan de la misma cámara, escena o autor. Los segmentos de baja amplitud usan RMS local y un umbral digital declarado; no se describen como voz, silencio absoluto ni corte. Los videos muestran PTS y time base cuando existen. Las muestras analíticas siguen separadas de la reproducción C.2.2: esta decodifica cuadros y PCM en memoria dentro de topes y solo alinea audio cuando sus timestamps lo permiten; si no, presenta explícitamente solo imagen. La descripción previa del visor sin audio era histórica. Los detalles y topes están en `MULTIMEDIA_ENGINE.md` y `SUPPORTED_FORMATS.md`.

### Bloque E: asociación, alcance y resultados multimedia

El inventario físico corresponde a miembros del ZIP con hashes y no se duplica por cada mensaje. Las referencias se conservan en `attachment_message_references` con líneas fuente, candidato(s), estado exacto/ambiguo/ausente y nombre registrado. La asociación por nombre requiere coincidencia literal; nombres iguales en varias carpetas se mantienen ambiguos. Los informes parciales incluyen solo archivos vinculados con mensajes dentro de su alcance, además de presentar aparte el total del análisis. EIE verifica la procedencia antes de consultar la caché.

EIE v1.5.0 informa cantidades de archivos físicos y referencias por separado, junto con legibilidad, límites y errores de decodificación. La forma de onda/espectrograma usa muestras derivadas de PCM; señales silenciosas pueden producir visualizaciones constantes sin que eso implique fallo de lectura o una interpretación sobre contenido hablado.

## Continuidad de presentación — 04/12/2026

Los ajustes de imagen/audio/video y UTF-8 no cambian esta metodología, el análisis versionado ni sus hashes. Conservar una vista previa en memoria exige el mismo contexto de origen, ID físico y referencia SHA-256; no constituye una verificación nueva ni autoriza leer evidencia durante un refresco. Toda operación nueva sigue verificando los bytes desde la copia de trabajo. Los diagnósticos Qt y los resultados históricos de pytest no prueban salida física ni autenticidad. Las seis etapas operativas de la demostración se relacionan con los requisitos existentes en `ACADEMIC_COMPLIANCE.md`; la aceptación actual está pendiente en `R4_ACCEPTANCE.md`.
