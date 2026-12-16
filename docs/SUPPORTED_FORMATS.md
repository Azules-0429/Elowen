# Formatos soportados y límites verificados

La evidencia se analiza únicamente desde una copia de trabajo cuya procedencia se valida antes y después. Los fixtures de compatibilidad son sintéticos. Una firma reconocida no garantiza que todas las variantes de un contenedor o codec sean decodificables. El resultado conserva por separado formato detectado, extensión declarada, estado, warnings y versiones de bibliotecas.

| Formato/codec | Validación real en esta línea | Alcance y límites |
|---|---|---|
| JPEG, PNG, GIF, WebP | Pillow decodifica; ZIP sintético de demostración procesa JPEG/PNG/WebP; GIF tiene fixture unitario | Máximo multimedia 25 MiB, máximo imagen 20 MP; vista previa interna acotada a 2048 px/8 MiB. EXIF/GPS mediante Pillow/ExifRead; XMP estándar JPEG mediante `defusedxml`; IPTC JPEG mediante lector local. Los metadatos declarados no se autentican. |
| H.264 en MP4 | Fixture de demostración silencioso y fixture C.2.2 con pista AAC; decodificación PyAV registrada en pruebas históricas | Solo los perfiles concretos de los fixtures, no todos los perfiles/variantes. EIE deriva hasta tres muestras; el reproductor decodifica secuencia de cuadros y PCM en memoria hasta 120 s, 1800 cuadros y 64 MiB combinados. Audio condicionado a timestamps alineables; salida física pendiente para la revisión actual. |
| Opus en OGG | Fixture de demostración codificado y decodificado por PyAV; reproducción local convierte a PCM y entrega a `QAudioSink` | Decodificación acotada; forma de onda/espectrograma. La salida física requiere dispositivo Qt compatible y se valida manualmente. |
| AAC en M4A/ISO-BMFF | Fixture sintético AAC codificado/decodificado mediante PyAV | Solo la variante generada fue validada. Variantes AAC, perfiles, edit lists o cifrado pueden fallar explícitamente. |
| MP3 | Fixture sintético MP3 codificado/decodificado mediante PyAV | Solo el fixture probado. Decodificación para análisis local y PCM para reproducción bajo petición. |
| WAV | Fixture de demostración PCM y lector PyAV; se preservan metadatos de streams | Máximo multimedia 25 MiB; formatos WAV no PCM o extensos pueden exceder límites. |
| XMP/IPTC | XMP sintético JPEG parseado; IPTC se consulta en JPEG mediante Pillow | Lectura acotada, XMP no se valida como auténtico; soporte XMP en contenedores no probado permanece no confirmado. IPTC ausente y no soportado se expresa como estado explícito. |
| Otros contenedores/codecs | No declarados como decodificables salvo los casos arriba validados | Se puede reconocer una firma, pero `UNKNOWN_FORMAT`, `SIGNATURE_ONLY` o `UNREADABLE` no implican decodificación. Sin descifrado de multimedia cifrada. |

## Métodos derivados de C.2.1

- Imágenes: histogramas RGB y luminancia de 256 bins; aHash perceptual 8×8 en escala de grises usando Pillow LANCZOS. Comparación por distancia Hamming de 64 bits, umbral EIE configurable de 0 a 16 (por defecto 4), comparaciones acotadas a 256 imágenes. Se emite `PERCEPTUAL_IMAGE_MATCH_CANDIDATE` para hashes de contenido SHA-256 distintos cuya distancia perceptual no supera el umbral, incluido cero; los SHA-256 iguales se gestionan por la regla exacta de duplicados. No equivale a identidad, autenticidad ni prueba de origen.
- Audio: PyAV decodifica hasta 60 s y remuestrea a mono s16 de 16 kHz para análisis. Incluye pico, RMS, fracción saturada y dBFS respecto a amplitud digital normalizada 1.0 (0 dBFS); el suelo se acota a un LSB s16. Segmentos de baja amplitud son ventanas de 100 ms con RMS ≤ -50 dBFS y duración ≥ 0.5 s, con máximo 64. No son detección de voz, silencio absoluto ni indicio de edición. Los gráficos incluyen forma de onda relativa y espectrograma FFT de ventana 1024/salto 512; dB del espectrograma son magnitudes relativas, no presión sonora.
- Video en GUI: desde C.2.2 decodifica la secuencia de cuadros PyAV y la pista PCM a memoria, separadas de las tres muestras analíticas del EIE. Presenta PTS/time base disponibles y usa el reloj de audio cuando hay salida activa y timestamps fiables/alineables; de otro modo informa la reproducción solo de imagen. No es streaming ni decodificación progresiva ilimitada. Límites: 120 s, 1800 cuadros y 64 MiB combinados; se señala truncamiento al alcanzar topes.

## Integridad y procedencia de derivados

El multimedia se lee desde bytes expandidos en memoria de un ZIP verificado, emparejados por nombre y SHA-256 registrado. Cada derivado visual (fotograma, histograma, forma de onda, espectrograma) tiene SHA-256 de payload y referencia SHA-256 del adjunto. SQLite v9 los conserva como BLOB limitado a 2 MiB por archivo, 64 MiB y 256 derivados por ejecución; al alcanzar el tope, se registra una advertencia y se omiten salidas restantes. Antes de incluirlos en un informe se valida nuevamente el hash de salida y su enlace a la referencia de origen. No se guardan derivados en almacenamiento de evidencia preservada.

## Herramientas y distribución

PyAV 19.0.2 incluye bibliotecas nativas FFmpeg dentro de su wheel. El código operativo no invoca `ffmpeg.exe`, `ffprobe.exe`, `exiftool.exe`, VLC ni otro reproductor; tampoco busca en PATH ni contacta servicios de Internet. El generador sintético usa codificadores PyAV en proceso. El procesamiento forense está diseñado y probado localmente; el paquete limpio de Windows sin conexión todavía no se ha validado. La distribución deberá incorporar runtime Python, PySide6 y plugins, bibliotecas/códecs nativos, recursos, traducciones, plantillas y textos de licencias. ExifRead usa BSD-3-Clause y defusedxml la licencia PSF; PyAV y sus bibliotecas FFmpeg tienen obligaciones de licencia propias. La auditoría exacta de binarios/códecs redistribuidos, en particular H.264/libx264, queda pendiente para E.1. Qt Multimedia entrega a `QAudioSink` PCM decodificado localmente; no garantiza soporte nativo de todos los contenedores/códecs.

## Interfaz y demostración sintética

El espacio multimedia presenta las imágenes desde una vista previa en memoria, permite zoom de 5–400 % (con límite de píxeles de visualización), y ofrece reproducción de video acotada con play/pause/stop, posición y exportación auditada del fotograma. El inventario y la vista previa no requieren una ejecución EIE. El audio se decodifica a PCM y se entrega a `QAudioSink` tras una acción expresa. La GUI offscreen valida estados y transiciones, no la salida física de altavoces/auriculares.

Para generar el ZIP demo en Windows CMD, use una carpeta vacía accesible fuera del proyecto:

```cmd
scripts\generate_synthetic_multimedia.cmd "%USERPROFILE%\Documents\Elowen-Synthetic-Demo"
```

El archivo resultante es `elowen_whatsapp_multimedia_synthetic.zip`; `manifest.json` al lado registra que los mensajes, identidades, marcas temporales, coordenadas, metadatos y medios son sintéticos. El generador usa Pillow, NumPy y PyAV integrados. No sobrescribe contenido: el destino debe estar vacío. La demostración incluye imagen con EXIF/GPS sintético, XMP/IPTC, PNG/WebP, H.264/MP4, Opus/OGG, WAV, AAC/M4A, MP3, duplicados, archivo mal rotulado, entrada multimedia dañada, adjunto ausente, marcador omitido y chats individual/grupal. El contenedor MP4 es silencioso.

WhatsApp SQLite (`msgstore`) no se consulta: no hay un adaptador respaldado por esquema/fixtures. No se leen WAL/SHM ni se descifra crypt12/14/15.

El inventario preliminar de licencias instalado en `.venv` está en `docs/THIRD_PARTY_LICENSES.md` y `THIRD_PARTY_NOTICES.md`; la configuración exacta de DLL/códecs nativos y la autorización de redistribución quedan pendientes de R5.1.

## Reproduccion interna C.2.2

La reproduccion sintetica completa fue validada para MP4 con H.264 y pista AAC con PyAV, incluyendo decodificacion de los cuadros del fixture y PCM, seguido de controles Qt offscreen. Esto acredita decodificacion de ese fixture/version, no todos los perfiles H.264/AAC ni salida fisica de video. El audio Opus/OGG sigue por PyAV a PCM/QAudioSink y su salida fisica fue confirmada manualmente por la usuaria. Los limites vigentes son 120 segundos, 1800 cuadros y 64 MiB combinados por reproduccion; cuando se alcanza un tope, la GUI marca el resultado como limitado. No se necesitan FFmpeg/FFprobe/ExifTool en PATH ni programas de reproduccion.

## Asociacion y conteo de adjuntos (Bloque E)

El inventario ZIP contiene una sola fila con hashes por miembro físico. Las menciones de nombres se conservan en `attachment_message_references`, incluidas repeticiones por mensaje. El nombre literal completo puede asociarse si coincide exactamente con un miembro; si el basename coincide con varios miembros, todos quedan como candidatos ambiguos. No se aplica similitud aproximada. Los marcadores omitidos se reconocen para variantes representativas en español e inglés; el parser no promete compatibilidad universal con todas las localizaciones de WhatsApp.

Los contadores distinguen archivos físicos del análisis, archivos del alcance, referencias, asociaciones exactas/ambiguas, referencias ausentes, marcadores omitidos, archivos procesados, legibles, limitados y errores. La existencia de una extensión reconocida no implica decodificación correcta.

## Alcance de la actualización del 04/12/2026

Se aclaran las descripciones antiguas del visor por muestras/sin audio frente al reproductor C.2.2; no se añade ningún contenedor, códec, perfil ni validación nueva de decodificación. Las correcciones actuales afectan widgets/presentación y herramientas UTF-8. El checkpoint previo registra 265 casos aprobados antes y 270 después de aquella sesión; las siete regresiones añadidas en esta continuación y el árbol actual completo aún no se han ejecutado por falta de sandbox OS conforme a `security-audit`. La confirmación física antigua de Opus permanece histórica, no acredita la revisión actual. Ver `R4_ACCEPTANCE.md` y `../OPENCODE_PROGRESS.md`.

## Document Intelligence R4.2

La inspección documental usa solo el `attachment_id` físico de un análisis completado y la copia de trabajo verificada. La extensión sirve para inventario/filtro; la detección compara firmas PDF y partes OOXML reales, y TXT/CSV requieren decodificación estricta UTF-8 o Windows-1252. Solo los formatos listados abajo se envían a extractores. El contenido se representa como texto plano o un raster local QtPdf; no se ejecutan macros, fórmulas, scripts, objetos, enlaces ni relaciones externas.

| Formato | Extracción/visor implementado | Restricciones y estados |
|---|---|---|
| PDF | Texto por página, propiedades declaradas, total de páginas; visor QtPdf local con página y zoom | Hasta 64 MiB de entrada y 500 páginas; texto hasta 2.000.000 caracteres. No se descifra; PDF cifrado, dañado o sin texto conserva estado explícito. Render en memoria limitado a 8 millones de píxeles por imagen. |
| DOCX | Párrafos, encabezados/pies, tablas y propiedades declaradas | OOXML preflight: 4096 miembros, 64 MiB/miembro, 256 MiB total, razón máxima 200; 100.000 párrafos, 10.000 tablas, 100.000 filas y 512 columnas; texto total 2.000.000 caracteres. |
| XLSX | Selector por hoja; celdas con fórmula como texto y valor almacenado si está disponible | 128 hojas, 100.000 filas, 512 columnas, 1.000.000 celdas y 2.000.000 caracteres; no se evalúan fórmulas ni se siguen vínculos externos. |
| PPTX | Texto/tablas por diapositiva y propiedades declaradas | 500 diapositivas; topes OOXML compartidos de miembro, expansión, texto, filas y columnas. No se ejecutan macros/objetos. |
| TXT | Texto plano con UTF-8 estricto y fallback Windows-1252 | Hasta 64 MiB de entrada y 2.000.000 caracteres. Un TXT adjunto se inventaría como documento si no se parsea como exportación de chat; el nombre `chat.txt` conserva el rol histórico de fuente de conversación. |
| CSV | Tabla de filas/celdas; expresiones como `=...` permanecen texto literal | Hasta 100.000 filas, 512 columnas y 1.000.000 celdas; no se evalúan expresiones. |

La persistencia v12 es aditiva: inserta un registro por inspección en `document_analysis_results`, con caso/evidencia/copia/análisis/adjunto, hash de origen, extractor, estado, datos extraídos, actor declarado y hora UTC. No reemplaza análisis anteriores ni modifica filas del inventario, evidencia o informe. Resultados de hasta 16 MiB serializados se aceptan; no se guardan bytes de documentos ni imágenes de vista. Se audita el evento de persistencia sin texto de mensaje ni contenido extraído.

El generador sintético es `scripts\generate_synthetic_documents.cmd`; crea PDF, DOCX, XLSX, PPTX, TXT, CSV, PDF dañado/cifrado, una referencia ausente y basenames duplicados en ZIP. Miembros, hashes y fecha ZIP se fijan para repetibilidad; el PDF cifrado usa RC4-40 solo como fixture artificial para comprobar el estado `ENCRYPTED`, nunca como seguridad moderna. No contiene datos reales. El generador exige carpeta vacía fuera del proyecto y de los proyectos protegidos.

**Validación de esta unidad D4–D7 pendiente**: la usuaria confirmó 336/336 (incluido 19/19 documental) para D0–D3. Esa aceptación no valida los nuevos visores, esquema v12, generador ni pruebas descritas en esta continuidad. Las pruebas deben ejecutarse con el entorno/launcher CMD autorizado; Qt offscreen no sustituye la inspección visual en Windows.

## Geospatial Intelligence R4.3

Geospatial review reuses persisted EIE `COORDINATE_TEXT`, `URL_TEXT`, and `EXIF_GPS_COORDINATE` artifacts for a single completed run. Coordinate text and `geo:` URIs are range-checked; Google Maps URLs are parsed locally only when their host is allowlisted. Short links are not resolved and remain unknown. EXIF is declared metadata and is shown separately from a location shared in a message. All observations retain stable context/source IDs and available source or attachment SHA-256 values. They do not establish physical presence. See [`GEOSPATIAL_INTELLIGENCE.md`](GEOSPATIAL_INTELLIGENCE.md) for exact semantics and limits. The base map is an app-authored offline schematic; it is not a navigation or boundary map.
