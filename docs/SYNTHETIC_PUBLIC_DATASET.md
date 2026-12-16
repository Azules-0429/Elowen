# Dataset sintético de práctica — R5.4.5

La carpeta [demo-data/reduced-no-h264](../demo-data/reduced-no-h264/manifest.json) incorpora tres ZIP sintéticos propios para repetir el flujo forense. El consentimiento comunicado figura en [PUBLICATION_CONSENT_RECORD.md](../PUBLICATION_CONSENT_RECORD.md).

| ZIP | Alcance |
|---|---|
| [01_conversations.zip](../demo-data/reduced-no-h264/01_conversations.zip) | Chats, participantes, imagen y audio de práctica. |
| [03_documents.zip](../demo-data/reduced-no-h264/03_documents.zip) | Documentos y referencias, incluidos ejemplos dañados o cifrados. |
| [04_geospatial.zip](../demo-data/reduced-no-h264/04_geospatial.zip) | Observaciones de ubicación sintéticas. |

1. Trabaje sobre una instalación fuente y una carpeta de datos nueva.
2. Cree un caso de práctica e importe cada ZIP individual, no el ZIP contenedor de distribución.
3. Verifique integridad, cree copias de trabajo y analice. Genere el informe según el alcance seleccionado.
4. Compare tamaño y SHA-256 con el manifiesto antes y después de utilizar la evidencia original.

No se incluye 02_multimedia.zip ni el fixture H.264. No se distribuye el conjunto completo ni el archivo integral mostrado en el video; este subconjunto cubre prácticas representativas, no la reproducción exacta de todo el video. Los criterios dependientes de video o formatos omitidos se deben registrar NOT RUN. La presencia de archivos no acredita reproducción física ni compatibilidad universal.
