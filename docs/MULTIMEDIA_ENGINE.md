# Elowen Multimedia Forensic Engine

## Flujo y preservación

El motor multimedia opera dentro del EIE sobre bytes de adjuntos leídos desde una copia de trabajo de ZIP cuya procedencia se verifica antes y después. El miembro debe coincidir con el nombre y SHA-256 persistidos. No se extrae al almacenamiento de evidencia preservada ni se ejecutan adjuntos. Previews se mantienen en memoria; derivados se guardan en SQLite v9 con el SHA-256 del medio de origen y del payload generado. Se aplican topes de 25 MiB por medio, 20 millones de píxeles por imagen, 2 MiB por derivado, 64 MiB y 256 derivados por ejecución.

## Fotografía

Pillow identifica y decodifica variantes probadas JPEG, PNG, WebP y GIF; ExifRead extrae un conjunto acotado de etiquetas EXIF/GPS en JPEG, Pillow lee campos EXIF y datos IPTC JPEG, y `defusedxml` procesa el paquete XMP JPEG acotado. Ningún metadato embebido está autenticado. La vista previa usa una transformación derivada acotada; zoom, ajuste a ventana y rotación operan sobre píxeles de visualización y nunca reescriben el original.

Se calculan histogramas RGB/luminancia de 256 bins y un aHash 8×8 en gris con Pillow LANCZOS. EIE 1.4.0 permite configurar un umbral de distancia Hamming entre 0 y 16. Se comparan como máximo 256 imágenes legibles y hashes de contenido distintos. El resultado `PERCEPTUAL_IMAGE_MATCH_CANDIDATE` se emite cuando la distancia Hamming no supera el umbral (incluida distancia 0 entre bytes diferentes); es solo una coincidencia candidata para revisión visual y conserva IDs de evidencia y mensaje disponibles. Los duplicados SHA-256 exactos se informan por separado.

## Audio

PyAV decodifica señales hasta 60 s, remuestrea a mono s16 de 16 kHz y calcula cantidad de muestras, pico, RMS, fracción de muestras saturadas y niveles dBFS. 0 dBFS representa la amplitud máxima digital normalizada 1.0; no es una medida acústica. El detector de baja amplitud agrupa ventanas de 100 ms con RMS ≤ −50 dBFS y duración mínima de 0.5 s; expone como máximo 64 intervalos. Son descriptores numéricos, no detección de voz, hablante, manipulación o intención. Se derivan forma de onda relativa y espectrograma FFT (ventana 1024, salto 512). La GUI decodifica PCM de la copia verificada a memoria y entrega audio a QAudioSink solo tras pulsar reproducir. El entorno Qt offscreen no certifica el funcionamiento físico de altavoces o auriculares.

## Video y limitaciones de reproducción

PyAV registra streams, contenedor, duración disponible, bitrate informado si lo proporciona, códecs, dimensiones, FPS/tasa promedio y PTS/time base. El EIE deriva hasta tres muestras analíticas, separadas del reproductor. Desde C.2.2, la GUI decodifica la secuencia de cuadros a memoria hasta 120 s, 1800 cuadros y 64 MiB combinados, con audio PCM cuando sus timestamps permiten alineación fiable. Si no, comunica la limitación y permite solo imagen. No es streaming ni decodificación progresiva ilimitada; al alcanzar topes termina en el último tramo decodificado. La descripción anterior sin pista de audio correspondía al visor previo a C.2.2, no al reproductor vigente.

## Autosuficiencia y confianza

El procesamiento usa PyAV y sus bibliotecas nativas incluidas, Pillow, ExifRead, defusedxml, NumPy, Matplotlib y Qt Multimedia. La aplicación no invoca `ffmpeg.exe`, `ffprobe.exe`, `exiftool.exe`, VLC, otros reproductores, PATH ni servicios de red. Los codecs, contenedores y variantes realmente probados están enumerados en `SUPPORTED_FORMATS.md`; reconocimiento de firma por sí solo no indica capacidad de decodificación. El empaquetado en Windows limpio/offline y la auditoría final de licencias nativas siguen pendientes de E.1.

## C.2.2: reproduccion audiovisual

La reproduccion de video usa el identificador estable del adjunto y vuelve a verificar la procedencia del analisis y de la copia de trabajo antes y despues de decodificar. El nombre del miembro ZIP y su SHA-256 deben coincidir con el registro; los bytes del miembro se vuelven a hashear antes de usarlos. Una asociacion de mensajes AMBIGUOUS_MATCH describe atribucion ambigua, pero no bloquea la vista si el adjunto y su contenido estan verificados. La interfaz no atribuye el archivo a un mensaje concreto.

PyAV decodifica en memoria todos los cuadros hasta los topes de 120 s, 1800 cuadros, 64 MiB combinados de derivados de reproduccion y 20 millones de pixeles por cuadro. Los cuadros JPEG se verifican por SHA-256, se convierten a QImage y se presentan segun PTS/time_base; si falta PTS, el ritmo promedio es una estimacion. Cuando existe pista de audio, PyAV la convierte a PCM con el mismo presupuesto agregado y Qt QAudioSink la reproduce tras la accion expresa del investigador. El reloj de audio gobierna la posicion cuando la salida esta activa; la secuencia de cuadros y el audio son datos de reproduccion transitorios, no resultados analiticos persistidos. Al truncar por limites, la reproduccion termina en el ultimo cuadro decodificado.

La extraccion forense de fotogramas muestreados de EIE sigue separada del reproductor. No se afirma reproduccion fisica de video por pruebas Qt offscreen; esta comprobacion requiere observacion en la maquina Windows. La salida fisica de audio fue confirmada manualmente por la usuaria; esa confirmacion se registra separada de las pruebas automatizadas.

La pista solo se conecta al reproductor si las marcas de tiempo iniciales de audio y video estan disponibles y se pueden alinear. El PCM se adelanta con silencio o se recorta segun el desfase medido. Si faltan timestamps fiables o el ajuste excede el presupuesto, Elowen lo indica y permite reproducir solo la imagen, sin aparentar sincronizacion.

## Bloque E: estados y contadores

El EIE v1.5.0 conserva la asociación de mensajes a archivos físicos por separado y presenta el inventario de archivos completo frente al alcance seleccionado. `READABLE` solo se registra cuando análisis de contenedor y visualizaciones terminan correctamente; errores al crear derivados invalidan el resultado de legibilidad. Se corrigió el caso de espectrograma constante/silencioso con un rango de color estable, sin cambiar PCM ni estadísticas de señal. Los conteos y estados pertenecen al hash analítico versionado; los hashes anteriores permanecen intactos.

## R4 GUI follow-up (01/12/2026)

The multimedia inventory is available before EIE. The main preview path remains ID-bound and revalidates evidence, work-copy and exact member SHA-256 before/after decoding. `ImagePreviewResult` and `AudioPlaybackResult` are typed application results converted to existing dictionary transport for the task runner. Image decoding creates an in-memory PNG derivative; the UI copies `QImage` into a GUI-thread `QPixmap`, preserves it across same-selection terminal refreshes, and supports fit/zoom/rotation without changing source bytes. Display zoom is capped at 12 million pixels.

Independent audio now tries the same s16/48 kHz/stereo output profile as the user-confirmed audible video path when the current device supports it, then negotiates an explicitly supported fallback. The waveform is calculated from decoded PCM samples and conveys amplitude observations only. Container/codec labels appear after a successful decode and update presentation state only; historical analysis records and hashes are not rewritten.

The Multimedia tab now uses adjustable splitters for inventory/properties and the type-specific viewer stack. It has a context header, operator field, search and type filters. The large EIE configuration panel is hidden only while the Multimedia tab is active. This GUI change has not yet been exercised on Windows; physical independent audio playback and video non-regression require user confirmation.

## Continuidad de interfaz — 04/12/2026

Las notas fechadas anteriores conservan sus resultados y límites históricos. El botón de imagen descarta el booleano emitido por `clicked` antes de resolver el `attachment_id`; su conexión directa anterior rechazaba el ID como `False`. Los píxeles se asignan a `QGraphicsPixmapItem` dentro de un viewport cuyo tamaño preferido no depende de cada imagen/cuadro. El video no cambia su motor, reloj ni pista PCM por estas correcciones de diseño.

Una imagen ya mostrada puede conservarse en memoria durante un refresco de inventario. Se restaura solo con el mismo contexto de origen (caso/evidencia/copia/análisis/ejecución), ID físico, referencia SHA-256 y fila visible/disponible. Se conservan estado de presentación, formato detectado, dimensiones del PNG, zoom y rotación. No se traslada el contexto de unos selectores nuevos a píxeles antiguos, no se vuelve a decodificar al refrescar y no se interpreta esta conservación como una nueva verificación de bytes. Todo acceso nuevo mantiene la verificación obligatoria del servicio.

La búsqueda incluye el nombre literal completo conservado del miembro ZIP aunque la celda muestre su basename. Los nombres iguales siguen distinguidos por ID y sus asociaciones a mensajes permanecen independientes. El inspector no presenta una vista conservada como `NOT_REQUESTED` ni confunde las dimensiones del original con las del derivado.

El audio independiente conserva PyAV → PCM en memoria → `QAudioSink`; no se sustituyó el controlador. Prefiere s16/48 kHz/estéreo si la salida lo admite y negocia alternativas soportadas. Los botones tienen política `Preferred` y volumen visible. La duración anterior a la decodificación es orientativa; se descartan valores no finitos y se acota el entero del slider, sin alterar metadatos o PCM. La duración efectiva sigue siendo la del PCM generado, hasta los límites de reproducción (120 s); el análisis de señal de 60 s es un proceso distinto.

El checkpoint previo registra 270 pruebas aprobadas, 36 cuadros de video y salida Qt independiente sin error. Esta continuación añade siete regresiones de UI/herramientas que no se han ejecutado por falta del sandbox exigido por `security-audit`. Ni aquellos resultados ni las capturas `WA_DontShowOnScreen` prueban audibilidad o sincronización observada. A 1240 × 750 el viewport de video registrado fue 421 × 120, estable pero reducido. Véanse `R4_ACCEPTANCE.md` y `../OPENCODE_PROGRESS.md` para el estado pendiente y los comandos. EIE y sus hashes/versiones históricas permanecen sin cambios.
