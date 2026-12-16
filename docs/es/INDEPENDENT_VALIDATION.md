# Elowen R5.4.5 — Guía de validación independiente

## Propósito y condiciones

Esta lista permite a una revisora validar una instalación fuente limpia en Windows x64 con Python 3.12. Use únicamente datos sintéticos autorizados, una carpeta de datos nueva y vacía y una copia de trabajo de la fuente. Utilice los tres ZIP de [demo-data/reduced-no-h264](../../demo-data/reduced-no-h264/manifest.json). Los criterios dependientes de video/H.264 u otros adjuntos omitidos deben quedar **NOT RUN**; no genere ni añada el fixture H.264. No use investigaciones, conversaciones, bases de datos o evidencias privadas. No se ha establecido un mínimo de hardware. La instalación necesita Internet para descargar wheels; la comprobación offline comienza después de completar la instalación.

La distribución portátil R5.4.5 es de uso interno y aceptación privada. Su redistribución pública permanece bloqueada. El alcance del consentimiento comunicado se documenta en [PUBLICATION_CONSENT_RECORD.md](../../PUBLICATION_CONSENT_RECORD.md). Esta guía no concede autorización adicional.

## Preparación

1. Obtenga el candidato fuente autorizado para la prueba y cree una copia de trabajo limpia. No instale dentro de un staging cuyo manifiesto deba permanecer intacto.
2. Use los ZIP individuales de la carpeta reducida incluida, comprobando hashes. No use el dataset multimedia excluido.
3. Use una carpeta de datos vacía y separada de la fuente. En CMD, ejecute la instalación indicada en [`INSTALLATION.md`](INSTALLATION.md). Compruebe que `pip check` finalice sin conflictos y registre la versión de Python y el resultado.
4. Cierre la conexión de red tras la instalación. Inicie Elowen mediante `scripts\run_source_windows.cmd`. La aplicación y recursos deben operar localmente; no abra enlaces de evidencia.
5. En Elowen, elija idioma y tema para las pruebas correspondientes. Para ES/EN, repita las verificaciones de interfaz/traducción marcadas.

## Criterios y registro

Marque **PASS** solo si observó el comportamiento y conservó evidencia de la comprobación; **FAIL** si contradice el criterio; **NOT RUN** si no pudo ejecutarlo. No convierta una prueba no ejecutada en PASS. Los resultados anteriores comunicados por la usuaria no rellenan esta hoja.

| ID | Comprobación | Criterio PASS | Estado | Captura/nota |
|---|---|---|---|---|
| V01 | Instalación limpia | Python 3.12 x64 detectado, instalación termina con código 0 y `pip check` sin conflictos. | NOT RUN | |
| V02 | Arranque y almacenamiento | La ventana inicia; los datos se guardan en el directorio aislado elegido, fuera de la fuente y del dataset. | NOT RUN | |
| V03 | Operación offline | Tras desconectar la red, la aplicación abre y navega sin solicitar servicios remotos. No se visitan URL extraídas. | NOT RUN | |
| V04 | Caso de demostración | Se crea un caso nuevo; no aparecen registros de otro caso ni información de usuario real. | NOT RUN | |
| V05 | Importación y preservación | Se importan ZIP sintéticos como evidencias separadas; tamaño/hash registrados y originales sin modificación. | NOT RUN | |
| V06 | Integridad | Verificación sobre evidencia y copia informa los hashes esperados o un estado explícito; no se afirma firma/inmutabilidad. | NOT RUN | |
| V07 | Copia de trabajo | Se crea desde evidencia verificada; su procedencia se verifica antes del análisis. | NOT RUN | |
| V08 | Parser WhatsApp | Se muestran chats individual/grupal, mensajes, participantes, fechas y advertencias conforme al fixture; no se inventan asociaciones. | NOT RUN | |
| V09 | Dirección de mensajes | Al seleccionar un ID estable de participante observado, se distinguen enviados/recibidos; los desconocidos no se fuerzan. | NOT RUN | |
| V10 | EIE | Se inicia explícitamente y se recupera la ejecución persistida del contexto seleccionado con advertencias/limitaciones. | NOT RUN | |
| V11 | Multimedia | Imágenes, video y audio se revisan dentro de formatos admitidos; estados, hashes y asociaciones faltantes/ambiguas se muestran. La reproducción física se valida aparte. | NOT RUN | |
| V12 | Documentos | PDF, DOCX, XLSX, PPTX, TXT y CSV presentan contenido/estado según el manifiesto; no ejecutan fórmulas, macros o enlaces. | NOT RUN | |
| V13 | Geolocalización | Coordenadas sintéticas se muestran localmente; un enlace corto permanece sin resolver y no se infiere presencia física. | NOT RUN | |
| V14 | Hallazgos | Se revisan observaciones candidatas y estado de revisión sin etiquetar personas como culpables. | NOT RUN | |
| V15 | Informes | Se producen PDF/HTML desde el contexto seleccionado; se revisan procedencia, anexos, manifiestos y verificación del paquete. | NOT RUN | |
| V16 | Persistencia | Tras cerrar y reabrir, permanecen el caso sintético y las ejecuciones elegidas, sin cruces con otro contexto. | NOT RUN | |
| V17 | Auditoría | Eventos relevantes aparecen en auditoría; no contienen texto de mensajes. | NOT RUN | |
| V18 | Idioma y tema | Etiquetas de interfaz cambian correctamente ES/EN y claro/oscuro; el contenido de evidencia se mantiene literal. | NOT RUN | |

No se han fijado conteos de salida de cada pantalla como criterios universales: consulte el manifiesto de la ejecución sintética y distinga mensajes parseados, archivos físicos, referencias, faltantes, omitidos y errores.

## Capturas requeridas

Use únicamente nombres, mensajes y valores del dataset sintético. Quite u oculte rutas personales, nombre de usuario de Windows, notificaciones y ventanas ajenas. No muestre base de datos, archivos de investigación ni conversaciones reales. Consulte la lista breve en [`PUBLIC_SCREENSHOTS.md`](PUBLIC_SCREENSHOTS.md).

1. Menú/contexto y caso sintético (ES y EN).
2. Mensajes individual y grupal con participante seleccionado.
3. Integridad, copia de trabajo y auditoría.
4. Resultado EIE, multimedia, Documentos y Ubicaciones.
5. Informe PDF o HTML y su verificación.

## Resultado de la revisora

- Nombre o identificador académico de la revisora: __________________________________
- Fecha y zona local declarada: _________________________________________________
- Sistema Windows/arquitectura: _________________________________________________
- Versión de Python: ____________________________________________________________
- Origen/revisión de la fuente (sin URL inventada): _________________________________
- Ruta y SHA-256 del ZIP sintético: ______________________________________________
- Ruta aislada de datos (sin información sensible): _________________________________
- Resultado global: **NOT RUN / PASS / FAIL** _____________________________________
- Incidencias (ID, pasos, resultado esperado/obtenido; no incluir contenido privado):

  ______________________________________________________________________________

  ______________________________________________________________________________

- Capturas adjuntas y nombres de archivo: _________________________________________
- Reproducción física de audio/video, si se realizó por separado: _____________________
- Observaciones/limitaciones pendientes: __________________________________________
