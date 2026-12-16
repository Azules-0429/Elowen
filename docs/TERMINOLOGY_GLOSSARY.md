# Glosario terminológico de Elowen

Este glosario fija las etiquetas preferidas para la interfaz, la documentación y los informes. Los códigos persistidos en SQLite, auditoría y procedencia conservan sus valores técnicos originales; este glosario solo normaliza su presentación.

| Español preferido | English | Uso en Elowen |
|---|---|---|
| Evidencia digital | Digital evidence | Archivo o conjunto de datos incorporado a un caso. |
| Evidencia preservada | Preserved evidence | Original almacenado sin modificaciones por Elowen. |
| Copia de trabajo verificada | Verified working copy | Copia cuyo contenido coincide con las huellas de referencia comprobadas. |
| Integridad criptográfica | Cryptographic integrity | Correspondencia entre bytes y valores hash registrados; no acredita autoría. |
| Huella digital SHA-256 | SHA-256 digest | Valor calculado sobre bytes identificados y con alcance declarado. |
| Archivo adjunto | Attachment | Archivo multimedia referenciado o incluido en una exportación. |
| Formato detectado | Detected format | Formato observado en los bytes, separado de la extensión declarada. |
| Metadatos originales declarados | Declared original metadata | Valores leídos de los bytes; no se consideran autenticados. |
| Procedencia | Provenance | Referencias que relacionan un resultado con evidencia, análisis y fuentes. |
| Cronología de comunicaciones | Communication timeline | Orden temporal presentado con la precisión y zona horaria disponibles. |
| Hallazgo candidato | Candidate finding | Observación generada por una regla, pendiente de revisión humana. |
| Hallazgo revisado | Reviewed finding | Observación cuyo estado de revisión se conserva con su historial. |
| Archivo derivado | Derived artifact | Salida analítica vinculada a su fuente y protegida por un hash propio. |
| Fotograma | Frame | Imagen decodificada de una posición temporal de video. |
| Fotogramas muestreados | Sampled frames | Selección de fotogramas para inspección; no equivale a reproducción completa. |
| Forma de onda | Waveform | Representación de amplitud de señal respecto al tiempo. |
| Espectrograma | Spectrogram | Representación tiempo-frecuencia calculada con un método documentado. |
| Informe técnico forense | Forensic technical report | Documento que explica alcance, método, resultados, hallazgos y limitaciones. |
| Reproducir video | Play video | Control para la reproducción audiovisual progresiva completa. |
| Visualizar fotogramas muestreados | View sampled frames | Control para recorrer cuadros extraídos para análisis, sin simular reproducción continua. |

Los estados legibles se traducen en pantalla y en informes. Sus códigos (`AVAILABLE`, `READABLE`, `VERIFIED`, entre otros) permanecen sin traducir en almacenamiento, auditoría y manifiestos técnicos.

| Miembro multimedia físico | Physical multimedia member | Archivo único identificado dentro del ZIP y registrado con hashes. |
| Referencia de adjunto | Attachment reference | Nombre de archivo mencionado por un mensaje; puede ser exacto, ambiguo o carecer de archivo físico. |
| Asociación exacta por nombre | Exact name association | Coincidencia literal con un solo miembro candidato; no prueba que el archivo fuera recibido por una persona. |
| Asociación ambigua | Ambiguous association | El nombre observado corresponde a más de un miembro físico candidato; no se selecciona uno automáticamente. |
| Alcance EIE | EIE scope | Conversaciones y/o fechas incluidas en una ejecución de análisis inteligente. |
