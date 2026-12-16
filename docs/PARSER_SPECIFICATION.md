# Especificación del parser de WhatsApp

## TXT

El parser `elowen.parsers.whatsapp_txt` procesa UTF-8 y UTF-8 con BOM, LF y CRLF. Conserva caracteres Unicode, emojis, marcas bidireccionales y el contenido original tal como se decodifica. Los bytes fuente nunca se reescriben. Ante bytes UTF-8 inválidos se usa U+FFFD y se emite `INVALID_UTF8_SEQUENCE`; los offsets se refieren a límites de línea del archivo fuente.

Se reconocen encabezados comunes Android (`fecha, hora - participante: texto`) y iOS (`[fecha, hora] participante: texto`) con horas 12/24, minutos/segundos y años de dos/cuatro dígitos. Las líneas siguientes se agregan al mensaje precedente y quedan anotadas por rango de línea y bytes. Una línea no reconocida antes del primer mensaje genera advertencia; no se descarta silenciosamente.

La opción de fecha acepta `AUTO`, `DMY` o `MDY`. `AUTO` solo normaliza cuando no hay ambigüedad; si ambos componentes de fecha caben en 1–12 y son distintos, guarda el literal pero deja `timestamp_local` vacío y añade `AMBIGUOUS_DATE`. Las fechas inválidas se anotan. No se infiere zona horaria ni se convierte a UTC, por lo que `timestamp_utc` permanece nulo en estos TXT.

La GUI admite opcionalmente una zona horaria IANA declarada por el investigador. Solo entonces se deriva UTC desde un timestamp local válido y no ambiguo. Horarios de cambio DST ambiguos o inexistentes permanecen sin UTC y generan advertencia; Elowen no elige un `fold` por cuenta propia.

El participante propietario es una entrada declarada opcional del investigador. Si coincide exactamente sin distinguir mayúsculas/minúsculas con una etiqueta observada, esa etiqueta se clasifica `SENT`, y las otras etiquetas de remitente `RECEIVED`. Si no se configura propietario, los mensajes de participante quedan `UNKNOWN`; las entradas de sistema quedan `SYSTEM`. En un grupo esta dirección es relativa a la cuenta propietaria y nunca infiere destinatarios individuales.

El tipo de conversación se puede declarar Individual o Grupal. En modo automático, más de dos remitentes observados permite una inferencia limitada de grupo; con menos remitentes queda `UNKNOWN`. Los grupos solo enumeran remitentes observados y la base de clasificación se conserva. No se afirma que esa lista sea completa.

Los indicadores de borrado/edición/llamada y multimedia se asignan solo por literales reconocibles en el texto. Edición requiere el marcador terminal `(edited)`/`(editado)`; llamada usa frases reconocibles de llamada y borrado requiere frases de borrado. Son indicadores de exportación, no recuperación de mensajes ni certificación de estado de la base original. Los nombres de archivo se reconocen por extensión; la asociación ZIP requiere coincidencia exacta de nombre única.

## ZIP

`elowen.parsers.whatsapp_zip` inspecciona la lista central y limita entradas, tamaño por entrada, tamaño expandido acumulado y razón de compresión; también controla bytes durante la lectura. Rechaza traversal, rutas absolutas/de unidad, dispositivos reservados, enlaces simbólicos, duplicados y colisiones case-insensitive, incluidos nombres equivalentes por puntos o espacios finales de Windows. Lee cada miembro en memoria con límites y no extrae ni ejecuta contenido. Cada TXT produce una conversación y fuente independiente.

Los tamaños de encabezado ZIP no se consideran suficientes: también se cuenta cada bloque efectivamente leído. Los resultados de nombres repetidos o referencias ambiguas se exponen sin elegir silenciosamente un mensaje.

## Versiones

Nombre de parser persistido: `whatsapp_txt` o `whatsapp_zip`; versión actual: `1.1.0` (marcadores de multimedia omitida ampliados y asociación ZIP exacta con referencias de mensaje separadas del inventario físico). Cada ejecución almacena la configuración (fecha, propietario, tipo de conversación y zona IANA declarada o nula), hashes de evidencia/copia y hashes SHA-256 de las fuentes internas. Los análisis históricos conservan su versión original.

## Referencias mensaje-adjunto (v10)

`attachments` representa miembros físicos. Un mismo archivo mencionado por varios mensajes produce una fila física y varias filas en `attachment_message_references`. Cada referencia registra conversación, mensaje, fuente, texto del nombre, estado y cantidad de candidatos físicos. Un nombre repetido en carpetas distintas conserva candidatos ambiguos; no se elige un candidato por distancia textual. Para miembros con espacios, el lector ZIP acepta el nombre completo solo cuando aparece literalmente en el mensaje con límites de token y coincide exactamente con un basename de miembro. Referencias sin miembro permanecen como `REFERENCED_MISSING` en la tabla relacional.

Los marcadores omitidos reconocen variantes representativas ES/EN, por ejemplo `<Media omitted>`, `<Multimedia omitido>`, `Audio omitted` y `imagen omitida`. No se afirma cobertura universal de versiones o idiomas. El texto fuente permanece intacto.

## Semántica AUTO y propietario observado (parser 1.2.0)

AUTO elige DMY cuando el primer componente supera 12 y el segundo es válido; elige MDY cuando el segundo supera 12 y el primero es válido. Valores distintos dentro de 1..12 quedan ambiguos y no generan timestamp normalizado. Valores iguales usan DMY únicamente si `datetime` valida la fecha. No se asigna zona horaria. `SENT`/`RECEIVED` requiere que un nombre de propietario seleccionado case-insensitivamente identifique de forma única una etiqueta observada en esta exportación; de lo contrario, todas las comunicaciones atribuibles a participantes quedan `UNKNOWN`.

Las referencias de nombre de archivo incluyen spans de caracteres en `text_original`; los spans no son offsets UTF-8. El análisis ZIP puede complementar un token parcial solo mediante coincidencia literal inequívoca con nombre exacto de miembro/basename tras retirar controles de formato de una copia de búsqueda. El original queda intacto.
