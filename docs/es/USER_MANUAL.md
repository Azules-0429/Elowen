# Elowen R5.4.5 — Manual de usuario

Elowen es una aplicación académica independiente para revisar localmente archivos y exportaciones relacionados con WhatsApp. No está afiliada con WhatsApp ni Meta. Este manual describe los módulos presentes en la interfaz; las variantes de formatos y códecs están limitadas a lo que se documenta en [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

## Índice

- [Antes de iniciar](#antes-iniciar)
- [Flujo forense recomendado](#flujo-forense)
- [Módulos de navegación](#modulos-navegacion)
- [Preparar evidencia sintética](#preparar-evidencia-sintetica)
- [Casos, evidencias e integridad](#casos-evidencias)
- [Conversaciones y contactos observados](#conversaciones-contactos)
- [EIE — análisis inteligente](#eie-analisis)
- [Documentos](#documentos)
- [Ubicaciones](#ubicaciones)
- [Hallazgos, auditoría e informes](#hallazgos-auditoria-informes)
- [Interpretación y límites generales](#interpretacion-limites)
- [Modalidades y publicación](#modalidades-publicacion)

<a id="antes-iniciar"></a>
## Antes de iniciar

1. Inicie la instalación fuente con [`INSTALLATION.md`](INSTALLATION.md) o utilice la distribución R5.4.5 autorizada para uso interno.
2. Elija **Español** o **English** y el tema claro u oscuro en las preferencias laterales. El menú puede contraerse; la barra de contexto muestra los identificadores seleccionados disponibles.
3. Para aprender o probar el flujo, use únicamente fixtures sintéticos. No apunte el almacenamiento de demostración a una investigación existente.

La aplicación mantiene separado el caso activo y sus selecciones de evidencia, copia de trabajo, análisis y ejecución EIE. Al cambiar un elemento padre, las selecciones descendientes incompatibles se invalidan; revise la barra de contexto antes de ejecutar acciones.

<a id="flujo-forense"></a>
## Flujo forense recomendado

```mermaid
flowchart TD
    A[Crear o seleccionar caso] --> B[Importar evidencia]
    B --> C[Verificar integridad]
    C --> D[Crear y verificar copia de trabajo]
    D --> E[Analizar exportación de conversación]
    E --> F[Revisar mensajes, adjuntos, fechas y advertencias]
    F --> G[Ejecutar EIE de forma expresa]
    G --> H[Revisar contactos, red, cronología y hallazgos]
    G --> I[Revisar documentos o ubicaciones]
    H --> J[Consultar auditoría]
    I --> J
    J --> K[Generar y verificar paquete PDF/HTML]
```

Las transiciones de la interfaz no inician por sí solas el análisis. Las operaciones que leen evidencia requieren una acción explícita y verifican la procedencia de la copia seleccionada.

<a id="modulos-navegacion"></a>
## Módulos de navegación

| Etiqueta ES / EN | Uso |
|---|---|
| **Inicio / Home** | Resumen del espacio de trabajo y accesos iniciales. |
| **Casos forenses / Forensic cases** | Crear y seleccionar casos y revisar su información registrada. |
| **Evidencias / Evidence** | Importar archivos al caso, revisar el inventario y crear copias de trabajo verificadas. |
| **Integridad / Integrity** | Ejecutar verificaciones de integridad sobre registros y copias disponibles. |
| **Conversaciones / Conversations** | Analizar una exportación admitida y revisar conversaciones y mensajes. |
| **Contactos y grupos / Contacts and groups** | Revisar etiquetas de participantes, teléfonos observados y grupos extraídos. |
| **Multimedia / Multimedia** | Revisar adjuntos físicos, referencias y el visor multimedia local. |
| **Cronología / Timeline** | Consultar fechas originales/normalizadas y distribuciones temporales. |
| **Red de comunicaciones / Communication network** | Revisar relaciones calculadas entre participantes y conversaciones para una ejecución EIE seleccionada. |
| **Hallazgos / Findings** | Revisar observaciones candidatas, su estado y las decisiones del investigador. |
| **Informes / Reports** | Generar el paquete PDF + HTML y verificar un paquete existente. |
| **Auditoría / Audit** | Consultar eventos, filtros, detalles, cadena SHA-256 y exportaciones de auditoría. |
| **Documentos / Documents** | Inventariar y analizar documentos desde copias verificadas; revisar sus visores e inspector. |
| **Ubicaciones / Locations** | Cargar expresamente observaciones de una ejecución EIE y revisarlas en el mapa local. |

<!-- Captura pendiente: menú lateral y barra de contexto en ES y EN. -->

<a id="preparar-evidencia-sintetica"></a>
## Preparar evidencia sintética

Los generadores no sobrescriben archivos y requieren una carpeta de destino existente y vacía. Ejecute CMD desde la raíz del proyecto. Use una ruta nueva dentro de Documentos; no reutilice carpetas.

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

Cada carpeta de salida debe estar vacía cuando se invoque su generador. Los ZIP y manifiestos generados contienen datos ficticios. Para mantener los datos de la aplicación separados, elija un almacén sintético nuevo:

```cmd
set "ELOWEN_SOURCE_DATA_DIR=%LOCALAPPDATA%\Elowen\synthetic-manual"
scripts\run_source_windows.cmd
```

En **Casos forenses**, cree un caso de práctica; en **Evidencias**, importe el ZIP sintético apropiado y siga los controles de integridad. Estos generadores sirven para prácticas específicas; no representan compatibilidad con todos los formatos de exportación reales.

<a id="casos-evidencias"></a>
## Casos, evidencias e integridad

### Casos forenses

Use **Crear nuevo caso / Create new case**, complete los datos solicitados y seleccione el caso activo. Los campos descriptivos son datos declarados del expediente; Elowen no autentica a quien los introduce. El manual no presupone una función de cierre, archivo o eliminación de casos.

### Evidencias

Seleccione el caso, pulse **Importar evidencia / Import evidence**, elija archivos de práctica y registre el operador declarado cuando se solicite. Elowen incorpora los archivos al inventario, calcula hashes y conserva la referencia de origen. La etiqueta del operador no es una autenticación.

Seleccione una fila y cree una copia con **Crear copia de trabajo verificada / Create verified working copy** o el control equivalente de la página. Verifique la copia antes del análisis. No analice el original desde su ubicación externa ni cambie los bytes de la evidencia preservada.

### Integridad

Use **Verificar integridad / Verify integrity** para volver a comprobar el material seleccionado. Una coincidencia SHA-256 detecta cambios con respecto al valor registrado; no es firma digital, autenticación, inmutabilidad ni prueba de autoría. Si la verificación falla, no continúe como si la procedencia fuera válida.

<a id="conversaciones-contactos"></a>
## Conversaciones y contactos observados

En **Conversaciones**, elija caso, evidencia y copia de trabajo. Configure, según lo que realmente se conozca:

- **Interpretación de fecha / Date interpretation**: seleccione el formato apropiado; valores ambiguos no se convierten en una fecha cierta por inferencia.
- **Zona IANA opcional / Optional IANA timezone**: úsela solo si hay fundamento para esa normalización. Un mensaje sin zona explícita no adquiere una zona original por esta opción.
- **Tipo de conversación / Conversation type** y **Propietario declarado / Declared owner**, cuando corresponda. El propietario es una etiqueta declarada asociada a un participante observado, no una identidad autenticada.

Pulse **Analizar evidencia / Analyze evidence**. Revise las pestañas de conversaciones/mensajes, contactos observados y grupos, multimedia física y referencias a archivos, cronología, estadísticas y advertencias. Puede filtrar por texto, fecha, participante, dirección, conversación y presencia de adjunto. Doble clic o los controles de referencias permiten navegar a mensajes o adjuntos relacionados cuando el vínculo está resuelto.

Los nombres y teléfonos son valores observados en la fuente. Una línea no reconocida puede generar advertencia; las líneas de continuación válidas forman parte del mensaje anterior. Las asociaciones de adjuntos se hacen por nombre literal exacto: se conservan las ambiguas y faltantes, no se inventan archivos físicos.

La pestaña **Contactos y grupos / Contacts and groups** de este módulo resume participantes y grupos de la conversación. La sección **Contactos / Contacts** dentro de EIE tiene otro propósito: importar VCF desde una copia verificada y revisar contactos declarados y correlaciones. No fusiona identidades.

<!-- Captura pendiente: análisis sintético con mensajes, grupos y advertencias visibles. -->

<a id="eie-analisis"></a>
## EIE — análisis inteligente

El motor EIE es local y determinista. Seleccione un análisis completado y revise la configuración disponible: reglas activas, palabras clave literales, umbral de actividad, alcance de conversación y, en la configuración avanzada, intervalo de fechas y distancia perceptual. Introduzca el nombre declarado del operador si se solicita. Pulse **Análisis inteligente / Intelligent Analysis**; el botón de cancelación solicita detener el trabajo. Seleccione expresamente la ejecución persistida que desea revisar.

Las pestañas relacionadas ofrecen:

- **Red de comunicaciones**: relaciones participante-conversación calculadas dentro del alcance seleccionado.
- **Cronología**: medidas y agrupaciones temporales derivadas.
- **Hallazgos**: candidatos de reglas y observaciones manuales, con filtro, detalle, estado de revisión, confirmación técnica, rechazo, edición y exportación JSON disponibles según la selección.
- **Multimedia**: inventario, búsqueda y filtros por tipo; inspector técnico, referencias, cronología y hallazgos vinculados; vista segura de imagen, controles locales de audio/vídeo y acciones de fotograma donde estén habilitadas.
- **Contactos**: seleccionar una evidencia VCF y su copia de trabajo verificada para importar tarjetas vCard 3.0/4.0 admitidas y revisar resultados.

Un candidato es una pista técnica para revisión, no prueba de identidad, intención, edición, delito o culpabilidad. **Confirmar observación técnica / Confirm technical observation** indica que el investigador revisó una observación técnica; no es una conclusión legal. Las correlaciones no fusionan personas.

### Interpretar multimedia

El inventario de adjuntos se puede revisar sin ejecutar EIE; las operaciones especializadas revalidan hashes y procedencia. Una vista de imagen segura es una representación derivada en memoria. Audio y vídeo se decodifican localmente dentro de límites; iniciar reproducción requiere una acción expresa. La interfaz offscreen o el estado Qt no demuestra que haya sonido físico: confirme la salida escuchando el dispositivo. No todos los perfiles de contenedor/códec están cubiertos; consulte [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="documentos"></a>
## Documentos

En **Documentos**, confirme la barra de contexto, busque por nombre o texto extraído, aplique el filtro de formato, seleccione una fila y use **Analizar copia verificada / Analyze verified copy**. El refresco del inventario no inicia una lectura documental.

Formatos y visores disponibles:

| Formato | Presentación |
|---|---|
| PDF | Páginas, control de zoom, texto extraído y renderizado local QtPdf. |
| DOCX | Párrafos y tablas como contenido de solo lectura, con propiedades declaradas. |
| XLSX | Selector de hojas, celdas, fórmulas como texto y valores almacenados disponibles. |
| PPTX | Texto y tablas organizados por diapositiva y propiedades declaradas. |
| TXT | Texto plano con codificación admitida explícitamente. |
| CSV | Contenido tabular; las expresiones se presentan como texto. |

El inspector muestra formato, estado, tamaño, SHA-256, procedencia, advertencias, limitaciones y hora UTC del análisis. Las pestañas inferiores muestran referencias de mensajes, texto extraído y hallazgos vinculados cuando existan. Una referencia textual no demuestra que el archivo físico esté presente; las coincidencias múltiples se declaran ambiguas. Macros, fórmulas, scripts, objetos y enlaces externos no se ejecutan ni se siguen. Cifrado, daño, falta de texto, formato no admitido, límites excedidos o fallo de integridad se muestran como estados explícitos.

<!-- Captura pendiente: inventario documental, visor PDF y inspector técnico. -->

<a id="ubicaciones"></a>
## Ubicaciones

Seleccione una ejecución EIE completada que coincida con el caso, evidencia, copia y análisis activos. Use **Cargar ubicaciones verificadas / Load verified locations**; la carga requiere esta acción expresa. Filtre entre ubicaciones compartidas, metadatos declarados y ubicación desconocida; seleccione observaciones en el inventario o la cronología. El mapa local admite zoom, desplazamiento, centrado y vista ampliada; los marcadores coincidentes se agrupan visualmente sin eliminar observaciones del inventario. Abra la fuente de mensaje o el adjunto mediante los controles disponibles.

Las coordenadas de texto y enlaces admitidos se interpretan localmente. No se consultan URL ni servicios cartográficos en línea. El mapa Natural Earth es contexto geográfico general, no cartografía de navegación ni evidencia original; el esquema de respaldo se identifica si faltan o fallan los recursos. EXIF GPS es metadato declarado no autenticado. Ninguna observación demuestra presencia física de una persona o dispositivo.

<!-- Captura pendiente: mapa offline, filtros, cronología e inspector en tema claro y oscuro. -->

<a id="hallazgos-auditoria-informes"></a>
## Hallazgos, auditoría e informes

### Hallazgos

Revise el detalle, el criterio, la fuente y las limitaciones. Cambie el estado de revisión solo cuando corresponda; se conserva el historial. Una exportación JSON es una salida del conjunto seleccionado, no reemplaza el resultado analítico canónico.

### Auditoría

Filtre eventos por caso, evidencia, operación o resultado; seleccione un evento para ver detalles. **Verificar cadena / Verify chain** comprueba la continuidad/hash de los eventos. Puede exportar JSON, CSV o un checkpoint cuando esos controles estén disponibles. La cadena no es almacenamiento inmutable y el nombre del operador no acredita identidad; los eventos no deben contener texto de mensajes.

### Informes

Seleccione caso, evidencia, análisis y ejecución EIE completada; complete el operador declarado y la conclusión manual. Puede escoger mensajes dentro del alcance EIE y derivados multimedia permitidos. **Generar informe PDF + HTML / Generate PDF + HTML report** crea un paquete nuevo con diez secciones, anexos y manifiestos. Use **Verificar paquete / Verify package** para comprobar un paquete existente. La selección y los hashes diferencian fuentes, resultados y derivados de exportación. Los informes no autentican el contenido de origen ni modifican resultados históricos.

<!-- Captura pendiente: formulario de informe, mensaje de resultado y verificación de paquete. -->

<a id="interpretacion-limites"></a>
## Interpretación y límites generales

- El análisis requiere formatos y variantes realmente soportados; una extensión o firma reconocida no garantiza que los datos se puedan decodificar. No existe un adaptador validado para `msgstore` SQLite ni descifrado de bases de datos WhatsApp.
- Las fechas sin zona siguen sin zona; las fechas ambiguas o inválidas no deben presentarse como certezas.
- Emails, teléfonos, URL, coordenadas, nombres, EXIF/XMP/IPTC y hallazgos son observaciones candidatas y metadatos declarados, no verificación de identidad, titularidad, autenticidad o ubicación.
- Una URL de evidencia no se abre; enlaces cortos de mapas no se resuelven. El procesamiento se mantiene local; no se envía evidencia a servicios externos.
- Los topes pueden limitar extracción, vista o derivados. Revise advertencias y limitaciones en vez de inferir que un resultado incompleto es exhaustivo.
- Los hashes ayudan a detectar cambios frente a referencias guardadas; no son firmas digitales ni autenticación.
- Las acciones del operador son etiquetas declaradas. Elowen no es un sistema de autenticación ni una conclusión judicial.

Para detalles técnicos y metodológicos, consulte [`../FORENSIC_METHODOLOGY.md`](../FORENSIC_METHODOLOGY.md), [`../INTELLIGENCE_ENGINE.md`](../INTELLIGENCE_ENGINE.md), [`../MULTIMEDIA_ENGINE.md`](../MULTIMEDIA_ENGINE.md), [`../GEOSPATIAL_INTELLIGENCE.md`](../GEOSPATIAL_INTELLIGENCE.md), [`../ACADEMIC_COMPLIANCE.md`](../ACADEMIC_COMPLIANCE.md) y [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="modalidades-publicacion"></a>
## Modalidades y publicación

- **Código fuente:** la instalación local fue validada según los resultados comunicados en el manual de instalación. Consulte PUBLICATION_CONSENT_RECORD.md y PUBLICATION_STATUS.md.
- **Portátil R5.4.5:** uso interno y aceptación privada únicamente.
- **Binario público:** redistribución bloqueada; estos manuales no levantan el bloqueo.

---

**Capturas:** los comentarios `Captura pendiente` identifican dónde incorporar capturas futuras. No se incluyen imágenes de sesiones reales; use siempre datos sintéticos.
