# Matriz de cumplimiento académico

Elowen corresponde al Tema 6: Análisis Forense de WhatsApp. Esta matriz no expresa porcentajes de cumplimiento. Una prueba sintética acredita únicamente su caso probado y no demuestra compatibilidad universal ni valida una exportación auténtica.

| Requisito | Módulo responsable | Método | Evidencia sintética / prueba | Resultado actual | Limitación | Validación manual pendiente |
|---|---|---|---|---|---|---|
| Gestión de caso | `CaseManager`, GUI | Registro local SQLite de número, nombre, responsable, fecha y descripción | `tests/test_cases.py`, `tests/test_ui_forensics.py` | Automatizado | Usuario/operador declarado no autentica identidad | Recorrer flujo GUI con el docente/investigador |
| Identificación y preservación de evidencia | `EvidenceManager` | Almacenamiento local preservado, MD5/SHA-1/SHA-256 y auditoría | Pruebas de importación/verificación; ZIP sintético A | Automatizado | Auditoría local no equivale a almacenamiento inmutable | Confirmar ruta y permisos en Windows normal |
| Copia de trabajo | `WorkCopyManager` | Copia independiente verificada antes/después del análisis | Pruebas de procedencia/tampering y E2E sintético | Automatizado | No modifica el original, pero depende del almacenamiento local | Verificar estados en GUI |
| Mensajes enviados/recibidos | Parser TXT/ZIP, AnalysisPage | Conservar contenido original, dirección según propietario declarado y referencias fuente | Android/iOS sintéticos, fechas ambiguas, multilínea y Unicode | Automatizado | Sin propietario explícito, dirección queda `UNKNOWN`; el parser no cubre todos los formatos | Revisar una exportación autorizada fuera de Codex |
| Contactos y participantes | Parser, VCF/EIE | Participante como etiqueta observada; vCard importada desde copia verificada y correlaciones sin fusión | `tests/test_intelligence_engine.py` VCF y escenarios TXT/ZIP | Automatizado | Un TXT no es una agenda completa ni autentica identidad | Revisar significado de nombres/números en GUI |
| Chats grupales | `AnalysisManager`, NetworkX | Participante↔conversación; no se infiere comunicación directa entre miembros | Escenario B y pruebas de red | Automatizado, tras suite focal | Membresía observada puede ser incompleta | Revisar escenario grupal en GUI |
| Adjuntos y asociaciones | `AnalysisManager`, migración SQLite v10, EIE | Miembro físico con hash separado de referencia a mensaje; coincidencia literal, candidatos ambiguos explícitos | Dos basenames duplicados, referencia repetida y nombre con espacios | Regresiones sintéticas aprobadas | No implica certeza sobre recepción o autoría | Comparar conteos de inventario en exportación autorizada |
| Fotografías | PyAV/Pillow/ExifRead, IntelligencePage | Firma, dimensiones, EXIF/GPS/XMP/IPTC, histogramas y vista previa en memoria | JPEG/PNG/WebP sintéticos; metadatos y hashes | Cubierto por pruebas previas y E2E sintético | Metadatos no autenticados; formatos dentro de límites publicados | Revisar zoom y presentación física |
| Ubicaciones compartidas y GPS declarado | Geospatial Intelligence, artefactos EIE y mapa Qt offline | Reutiliza coordenadas de mensajes, enlaces Maps ya presentes y GPS EXIF; rango y procedencia conservados | `tests/test_geospatial_engine.py`, `tests/test_ui_geospatial.py`, ZIP geoespacial sintético | Implementado estáticamente; validación CMD y visual pendiente | Enlaces cortos no se resuelven; EXIF no autentica ubicación; no infiere presencia física; mapa esquemático | Revisar navegación, marcadores, filtros, cronología y temas claro/oscuro en Windows |
| Audio/notas de voz | PyAV, NumPy, QAudioSink | Decodificar a PCM y derivar estadísticas/forma de onda/espectrograma | Opus/WAV y prueba de WAV silencioso | Automatizado; audio físico previamente reportado por usuaria | La prueba offscreen no acredita dispositivo actual | Confirmar salida y posición/pausa en Windows |
| Video | PyAV, Qt | Decodificar cuadros/PCM con límites, validar hashes y sincronizar cuando hay timestamps | MP4/H.264 sintético en E2E y regresiones de reproducción | Decodificación sintética aprobada | Qt offscreen no acredita imagen continua física | Confirmar reproducción, seek, pausa y audio en Windows |
| Cronología/estadística | `communication_analyzer`, GUI | Marcas originales/locales/UTC separadas; resumen por mensaje/participante/conversación | EIE determinista y filtrado sintético por alcance | Automatizado | Zona ausente no se infiere; etiquetas repetidas no fusionan personas | Comparar conteos de GUI con exportación de prueba autorizada |
| Hallazgos | EIE, `FindingsManager` | Reglas versionadas, fuentes/ líneas, revisión humana y limitaciones | Pruebas de hallazgos/procedencia e historial | Automatizado | Hallazgos automáticos son candidatos, no culpabilidad | Revisar interpretación durante demostración |
| Informe técnico PDF/HTML de diez secciones | Report Engine | Conteos de alcance, tablas, gráficos, anexos, manifiesto y verificación | Pruebas PDF/HTML/parcial/paquete; E2E sintético de escenario A | Automatizado en ejecución sintética | Renderizado/fuentes pueden variar por host; bytes exportados no son hash analítico | Inspección visual del paquete de escenario A |
| Auditoría y hashes | `AuditManager`, reportes | Encadenamiento SHA-256 y separación de hashes de evidencia, EIE, auditoría e informes | Pruebas de cadena, tampering y paquete | Automatizado | La cadena local detecta cambios observados; no es firma/autenticación | Revisar UI de auditoría |
| GUI bilingüe/temas | PySide6 y catálogos | Estados y códigos traducidos para ES/EN; tema claro/oscuro | Paridad de catálogos, pruebas Qt offscreen y ventanas reducidas | Automatizado parcialmente | No valida DPI/lectura visual en el escritorio Windows real | Revisar ambos idiomas, temas, escalas 100/125/150 % |
| Automatización local/autosuficiencia | PyAV/Pillow/SQLite/Qt | Sin procesos externos, PATH global ni servicios de red en flujo analítico | Revisión de importaciones/llamadas y pruebas sintéticas | Confirmado por inspección de código del entorno | Distribución autónoma aún no construida | E.1 en Windows limpio/offline |
| Documentación, video y sustentación | Documentación del proyecto | Manuales, matriz, archivos de escenarios, registro de limitaciones | Este documento y docs de Bloque E | Documentación de validación en progreso | Publicación/demo/sustentación no se declara realizada | Video demostrativo hasta 15-dic-2026; entrega y sustentación 16-dic-2026 |

## Valor académico publicado por la asignatura

Funcionalidad 20 %, automatización e integración forense 15 %, interfaz/UX 10 %, informe 10 %, repositorio y documentación 10 %, video demostrativo 5 %, sustentación 30 %. Estos pesos describen la evaluación del curso; no se convierten aquí en una estimación de nota o cumplimiento.

## Aceptación y distribución

El registro histórico previo es de 252 pruebas aprobadas de 252, resultado independiente de Windows CMD reportado por la usuaria (76,59 s; código 0); no es la línea base actual de 265 descrita en la actualización del 04/12/2026 al final de este documento. Ninguno equivale a aceptación física de audio/video, sincronización audiovisual, compatibilidad universal de codecs ni validación de distribución. La aceptación académica manual exclusivamente sintética está descrita en `R4_ACCEPTANCE.md`; el plan de distribución pendiente está en `R5_DISTRIBUTION_PLAN.md`.
## Actualización R4: acceso audiovisual (01/12/2026)

Los requisitos académicos de preservación, integridad y análisis de conversaciones no cambian. La pestaña Multimedia permite consultar los miembros físicos del ZIP y sus asociaciones por separado. Una coincidencia ambigua no impide consultar bytes cuya procedencia y SHA-256 se verificaron; tampoco convierte la asociación a mensajes en única.

Las imágenes se transforman únicamente para vista previa en memoria. El audio se decodifica localmente a PCM desde la copia de trabajo y la forma de onda representa muestras, no contenido verbal. El video conserva su reproductor previo. Ningún formato, metadato, ubicación, autoría o relación se infiere solamente por la extensión o el nombre declarado.

La aceptación automatizada independiente de 252 pruebas corresponde al árbol anterior a esta actualización. Las pruebas nuevas y la aceptación física/visual R4 están pendientes de ejecución/verificación independiente en Windows CMD.
# Actualización de presentación R4 (02/12/2026)

El espacio multimedia se organizó para facilitar la inspección, conservando la separación entre inventario físico, referencias de mensajes y hallazgos vinculados. Los enlaces de comunicación usan IDs persistentes y los textos se muestran como contenido de evidencia no ejecutable. Las vistas previas siguen verificando procedencia; la ambigüedad de una asociación mensaje-adjunto no equivale a ambigüedad del miembro físico con SHA-256 comprobado.

La actualización de UI no modifica la metodología ni convierte metadatos declarados o indicadores derivados en atribuciones. Los cambios no han sido revalidados por la suite completa ni por aceptación física desde CMD/Windows; las 264 pruebas reportadas se refieren al árbol previo. Ver `FORENSIC_STUDIO_DESIGN.md` y `R4_ACCEPTANCE.md`.

## Continuidad y seis etapas operativas — 04/12/2026

Las seis etapas siguientes corresponden a los seis requisitos obligatorios de `REQUIREMENTS.md`; son una guía del recorrido de Elowen, no una certificación de una norma externa ni seis motores nuevos:

| Etapa | Componentes y comprobación a conservar |
|---|---|
| 1. Gestión del caso | `CaseManager` y caso activo compartido; IDs compatibles entre páginas |
| 2. Identificación y preservación | `EvidenceManager`, inventario y hashes de referencia; originales intactos |
| 3. Integridad y copia de trabajo | `WorkCopyManager` y verificaciones antes/después; fallo cerrado ante cambios |
| 4. Examen y análisis especializado | `AnalysisManager`, parsers TXT/ZIP/VCF, EIE y multimedia local dentro de formatos/límites publicados |
| 5. Revisión de hallazgos | `FindingsManager`, fuentes y estados/historial; confirmado técnico no significa culpabilidad |
| 6. Presentación y trazabilidad | Report Engine PDF/HTML, anexos/manifiesto y auditoría; diez secciones conservadas |

Se comprobó estáticamente que no faltan archivos de código/recursos del respaldo previo ni funciones originales de prueba. Los motores, contratos, coordinación, esquema SQLite, versiones EIE y recursos botánicos permanecen sin cambios respecto a ese respaldo. Las modificaciones de esta continuidad están limitadas a presentación, launcher de pruebas, regresiones y documentación.

El checkpoint de la sesión anterior registra **265 aprobadas** antes de los cambios y **270 aprobadas** después. No son resultados producidos en esta continuación ni pruebas de CMD interactivo. Las siete regresiones nuevas y la suite completa del árbol presente están pendientes porque el entorno del agente no ofrece el sandbox OS requerido por `security-audit`.

Las diez secciones siguen siendo: información del caso, evidencia, integridad, metodología, herramientas, resultados, hallazgos, evidencia gráfica, conclusiones técnicas y anexos. No se modificó el generador ni se regeneraron informes o hashes históricos. Revisar su legibilidad, fuentes y valores exactos en anexos sigue siendo una prueba manual independiente.

No se anuncia cumplimiento académico completo ni una nota estimada. R4 físico/visual y R5 de distribución/licencias continúan abiertos. La nueva interfaz y las comprobaciones estáticas no autentican nombres, fechas EXIF ni identidad; no inferir autoría o culpabilidad. Procedimiento y separación de resultados: `R4_ACCEPTANCE.md` y `../OPENCODE_PROGRESS.md`.

### R4.2 — Document Intelligence (implementación D4–D7 pendiente de validación)

| Requisito académico | Evidencia incorporada | Limitación/aceptación pendiente |
|---|---|---|
| Preservación y procedencia documental | Lectura por attachment_id de copia verificada, hash SHA-256, historial append-only, auditoría UTC sin contenido | Ejecutar pruebas D1/D5 de cambios de contexto, cancelación, tampering y migración v12 |
| Automatización local | pypdf/python-docx/openpyxl/python-pptx y QtPdf locales, sin macros, fórmulas, enlaces o procesos externos | Ejecutar fixtures D6 en el venv; no declarar soporte universal por extensión |
| UX forense | Navegación desde Conversaciones, inventario, filtros, visores, inspector ES/EN, temas y paneles adaptables | Suite Qt y revisión visual manual Windows pendientes |
| Trazabilidad y licencias | Matriz, límites publicados y METADATA de siete paquetes documentales | Comprobar licencias efectivamente incluidas si se empaqueta; no se hizo build de distribución |
| Pruebas sintéticas | Generador con seis formatos, daño, cifrado, faltante y basename ambiguo; tests de extracción/QtPdf/nav/geometría | Generación, hashes y resultados de pruebas no fueron ejecutados en Codex |

La línea base de D0–D3 de 336 pruebas fue reportada independientemente por la usuaria. No se contabiliza como validación de D4–D7.
