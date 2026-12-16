# Elowen Forensic Studio — diseño y alcance R4

## Objetivo

Consolidar la interfaz de Elowen en un espacio de investigación consistente con la identidad botánica existente. Las capturas de referencia se usan como guía de jerarquía y distribución; no sustituyen los datos reales de cada caso ni justifican añadir valores ficticios a la interfaz.

## Espacio multimedia

- Encabezado contextual común con caso, evidencia, copia de trabajo, análisis, ejecución EIE y operador. Los valores se obtienen del contexto activo; las etiquetas no autentican identidades.
- Navegación lateral expandible. En modo compacto conserva los iconos y ofrece controles de tema e idioma en un menú accesible.
- Área de trabajo con divisores redimensionables: inventario, visor activo e inspector; un panel inferior con pestañas para referencias de mensaje, cronología relacionada y hallazgos vinculados.
- Las filas multimedia siguen usando identificadores estables. La asociación ambigua entre mensajes y un miembro no bloquea la vista previa del miembro físico cuando su hash y procedencia se verifican.
- El cambio de selección/contexto invalida vistas incompatibles. Los refrescos no inician operaciones forenses. La vista previa de imagen requiere una acción expresa del investigador.
- El inspector presenta propiedades verificadas en grupos y mantiene diferenciadas la información declarada, las observaciones derivadas, la integridad y la procedencia.
- Los paneles inferiores indican explícitamente cuando no hay filas. La navegación a una comunicación usa su ID estable y conserva el texto como texto plano.

## Reproducción y diagnóstico

La reproducción de video conserva su decodificación PyAV y salida Qt existentes. El visor de video usa una política de tamaño que impide que cada fotograma cambie el tamaño preferido del área de trabajo. La regresión automatizada comprueba estabilidad de la geometría ante imágenes de distinto aspecto; esto no valida presentación física en Windows.

La pantalla distingue la vista previa de imágenes del diagnóstico del dispositivo de audio. El diagnóstico puede emitir un tono sintético solicitado expresamente y muestra estado/error informado por Qt. Un estado Qt activo no prueba que el usuario haya oído el tono. No se usa contenido de evidencia para esta prueba de dispositivo.

## Estilo y preferencias

Los tokens de color están centralizados en `elowen/ui/design/tokens.py`; el tema se aplica mediante `assets/styles/forensic_studio.qss` junto con las reglas de componentes. Se conservan el logotipo, el icono, los modos claro/oscuro y los catálogos español/inglés. Los divisores, zoom, volumen y pestaña contextual elegida se guardan como preferencias locales; no se persiste contenido de evidencia en preferencias.

## Validación y límites

La referencia de 252 pruebas corresponde a una línea histórica reportada por la usuaria desde CMD, no a la línea base de esta corrección. El checkpoint del 04/12/2026 registra 265 aprobadas antes y 270 después de los cambios de la sesión interrumpida; fueron ejecuciones del agente, no aceptación CMD interactiva. Los cambios adicionales de esta continuación aún requieren `scripts\run_tests.cmd` en un entorno aislado conforme a `security-audit`. Deben validarse físicamente en Windows el diseño, la vista de imágenes, la reproducción de video y la salida de audio independiente, en ambas traducciones/temas y resoluciones documentadas en `R4_ACCEPTANCE.md`.

No se declara cerrado R4 ni se afirma que las capturas de referencia estén reproducidas pixel por pixel. La integración visual es una implementación revisable que conserva los motores e historial existentes.

## Ajustes de continuidad — 04/12/2026

- Se conserva la paleta botánica central: oscuro `#101C17` / `#1C3025` con acento `#B5CEA6`; claro `#F1F4EF` / blanco con acento `#527A59`. `ThemeManager` aplica los mismos tokens a `main.qss` y `forensic_studio.qss`; no se agrega una segunda identidad visual ni se reemplaza `assets/icons/elowen.ico`.
- El espacio multimedia usa proporciones iniciales 30/45/25 (inventario/visor/inspector), títulos con ajuste de línea y tamaño preferido de viewport independiente de su escena. Las preferencias de disposición v1 se migran a v2 para no restaurar el inspector invisible; los datos de caso y resultados no son preferencias de interfaz.
- Los controles se distribuyen en filas compactas. Los botones de audio/video conservan `QSizePolicy.Preferred`: `Ignored` junto a un stretch puede reducirlos a ancho cero. El padding compacto no impone alturas fijas; los mínimos por `QFontMetrics` siguen vigentes.
- El inventario admite elisión a anchos pequeños. Los tooltips conservan nombres/valores completos y la búsqueda contempla la ruta ZIP original. Dos basenames iguales no implican un mismo archivo ni una asociación única.
- Al refrescar la misma imagen se preservan pixmap, contexto de origen, formato/estado del inspector y transformaciones solo si siguen coincidiendo ID, referencia SHA-256, ejecución y disponibilidad. Los campos de presentación no cambian el resultado analítico persistido.

El harness anterior con plataforma Windows sin mostrar ventana registró divisores 291/437/244 a 1240 × 750 y 495/743/414 a 1920 × 1080. El viewport de imagen de la primera ventana fue 419 × 260 y conservó sus píxeles tras refresco. El de video permaneció en 421 × 120 y 727 × 356, respectivamente. La altura de 120 px es una limitación visible pendiente de evaluación de usabilidad; no se declara un diseño completo aceptado solo por no detectar solapamientos bajo ese harness.

Esta continuación añade cuatro regresiones UI y tres del launcher UTF-8, sin ejecución del proyecto por falta de aislamiento OS. La paridad de catálogos/placeholders y las 481 claves UI estáticas se revisaron sin importar módulos del proyecto. ES/EN, claro/oscuro, DPI, audibilidad, sincronización observada, icono de barra de tareas y PDF requieren la aceptación independiente descrita en `R4_ACCEPTANCE.md`. El siguiente cierre de diseño depende de esos resultados; no hay sustitución del motor forense ni de los controladores audiovisuales.
