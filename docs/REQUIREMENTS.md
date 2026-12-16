# Requisitos de Elowen

## Requisitos académicos obligatorios

1. Gestión del caso forense.
2. Identificación, inventario y preservación de evidencia digital.
3. Validación criptográfica antes del análisis, con MD5, SHA-1 y SHA-256.
4. Análisis especializado de contactos VCF 3.0/4.0, mensajes, grupos y multimedia verificada en exportaciones ZIP; bases msgstore siguen pendientes.
5. Generación y revisión de hallazgos trazables a evidencia, fuentes y método.
6. Informe automatizado en HTML o PDF con diez secciones: caso, evidencia, integridad, metodología, herramientas, resultados, hallazgos, evidencia gráfica, conclusiones y anexos.

También son obligatorias la GUI profesional, automatización local, integración funcional con Matplotlib/NetworkX para visualizaciones y funciones útiles al investigador. EIE implementa multimedia por firma, artefactos y reglas locales, correlación con procedencia revalidada, hallazgos y red bipartita. Un adaptador msgstore sigue pendiente hasta sustentar su esquema; los informes de diez secciones pertenecen al bloque D.

## Restricciones de diseño

- Python 3.12, PySide6, SQLite y procesamiento local.
- Conservar Elowen, “WhatsApp Forensic Intelligence”, “Every conversation has roots.”, logotipo e identidad botánica.
- Mantener español/inglés y temas claro/oscuro.
- Preservar originales, referencias hash y el historial existente.
- Los parsers deben conservar el texto original y no inventar zona horaria.
- La cadena de auditoría no equivale a almacenamiento inmutable ni autenticación.

## Mejoras opcionales

- Exportación de informes en el segundo formato además del formato académico principal.
- Gráficos adicionales de redes, actividad y distribución temporal, si se sustentan en datos extraídos verificables.
- Empaquetado instalable y firma del producto.

Los estados y pruebas actuales por requisito están en [TRACEABILITY_MATRIX.md](TRACEABILITY_MATRIX.md).

## Criterios de validación del Bloque E

- Los miembros multimedia físicos de un ZIP se inventarían una sola vez; las referencias de mensajes, sus nombres observados y los candidatos físicos se conservan por separado.
- El sistema no aplica coincidencias aproximadas al asociar nombres. Una referencia con varios miembros candidatos queda ambigua y no establece atribución.
- El EIE y el informe declaran el alcance seleccionado y presentan por separado inventario completo y conteos de alcance; un informe parcial no incorpora medios sin vínculo con los mensajes incluidos.
- La caché del EIE solo puede devolver resultados después de verificar la procedencia de la copia de trabajo.
- Formatos de marcador omitido, referencias exactas y metadatos son interpretaciones conservadoras; no prueban identidad, autoría, fecha ni autenticidad.
- Una salida multimedia se considera legible únicamente cuando la decodificación concluye; los errores de representación también deben registrarse como errores y no como éxito.
