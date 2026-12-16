# Elowen R5.4.5 — Instalación desde código fuente en Windows x64

Esta guía cubre el modo fuente de Elowen en Windows x64. No es una autorización para publicar código ni distribuir binarios.

## Índice

- [Estado de validación y modalidades](#estado-validacion)
- [Requisitos](#requisitos)
- [Instalación automatizada](#instalacion-automatizada)
- [Corrección de INC-VAL-004](#inc-val-004)
- [Instalación manual](#instalacion-manual)
- [Dependencias fijadas](#dependencias-fijadas)
- [Almacenamiento y ejecución](#almacenamiento-ejecucion)
- [Uso sin conexión](#uso-sin-conexion)
- [Solución de problemas](#solucion-problemas)
- [Referencias y capturas](#referencias-capturas)

<a id="estado-validacion"></a>
## Estado de validación y modalidades

| Modalidad | Estado | Alcance |
|---|---|---|
| Instalación desde código fuente | Validada localmente según resultados comunicados por la usuaria: CPython 3.12.15 x64, `ELOWEN_PYTHON`, código de salida 0, 31 dependencias instaladas y `pip check` sin conflictos. En una validación anterior se comunicaron ocho comprobaciones iniciales de interfaz aprobadas. | Estos resultados no equivalen a una ejecución de la suite completa ni a aceptación en todos los equipos Windows. |
| Distribución portátil R5.4.5 | Existe para uso interno y aceptación privada. | No redistribuirla públicamente. La autorización de redistribución binaria continúa bloqueada. |
| Publicación del código fuente | Candidato académico fuente. | Alcance según el consentimiento comunicado y PUBLICATION_STATUS.md. |

<a id="requisitos"></a>
## Requisitos

- Windows de 64 bits y **CPython 3.12 x64**. No se ha establecido un requisito mínimo de procesador, memoria o espacio en disco.
- Un paquete fuente limpio. El staging verificado no contiene entorno virtual; para instalar, trabaje sobre una copia separada del staging. La creación de `.venv` altera el contenido de esa copia de trabajo, por lo que no debe usarse el staging verificado como carpeta de ejecución.
- Conexión a Internet durante la instalación para descargar los wheels fijados desde el índice de paquetes configurado. Después de completar la instalación, la aplicación procesa localmente y sus recursos cartográficos y de interfaz son locales.
- No se requiere Office, VLC, FFmpeg, FFprobe, ExifTool ni privilegios administrativos.

<a id="instalacion-automatizada"></a>
## Instalación automatizada

Abra **CMD**, no PowerShell, en la raíz de una copia de trabajo del código fuente. El instalador usa un `.venv` existente solo si es un entorno virtual CPython 3.12 x64 válido y tiene `pip`. Si no existe, busca en este orden: `ELOWEN_PYTHON`, el launcher `py -3.12` y `uv`. Un `.venv` inválido no se reemplaza automáticamente.

Si desea elegir explícitamente el intérprete:

```cmd
set "ELOWEN_PYTHON=C:\ruta\a\Python312\python.exe"
scripts\install_source_windows.cmd
```

El valor es la ruta al `python.exe` de CPython 3.12 x64; no incluya comillas dentro del valor. Si ya existe un `.venv` válido en la copia de trabajo, este tiene prioridad y se utiliza ese entorno.

Sin `ELOWEN_PYTHON`, el instalador usa `py -3.12` cuando está disponible; como alternativa utiliza `uv` con `uv venv --python 3.12`. Luego instala exclusivamente wheels (`--only-binary=:all:`), ejecuta `pip check` y termina con código distinto de cero si falla una comprobación.

```cmd
scripts\install_source_windows.cmd
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
```

<a id="inc-val-004"></a>
### Corrección de INC-VAL-004

El problema validado era que la instalación podía fallar si no estaba disponible `py`, aunque ya existiera un CPython 3.12 x64 seleccionable. El instalador actualizado acepta `ELOWEN_PYTHON`, `py -3.12` o `uv`, valida arquitectura y versión, instala las 31 distribuciones fijadas y ejecuta `pip check`. La instalación limpia con `ELOWEN_PYTHON`, código 0, 31 paquetes y sin conflictos fue comunicada por la usuaria; no se presenta como una ejecución de pytest.

<a id="instalacion-manual"></a>
## Instalación manual

En CMD, desde la raíz de la copia de trabajo, cree `.venv` con una sola de estas opciones:

```cmd
py -3.12 -m venv .venv
```

O con una ruta explícita:

```cmd
"%ELOWEN_PYTHON%" -m venv .venv
```

O con uv:

```cmd
uv venv --python 3.12 .venv
```

Instale las dependencias de runtime y compruebe el entorno:

```cmd
.venv\Scripts\python.exe -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-source.txt
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
```

No se recomienda actualizar paquetes por separado: el archivo de requisitos fija el conjunto de 31 distribuciones observado para esta instalación. Los pins fijan versiones, pero no hashes de wheels; no constituyen por sí solos un lock criptográfico de artefactos.

<a id="dependencias-fijadas"></a>
### Dependencias fijadas

| Paquete | Versión | Paquete | Versión |
|---|---:|---|---:|
| `av` | 19.0.2 | `ExifRead` | 3.5.1 |
| `defusedxml` | 0.7.1 | `pypdf` | 7.3.1 |
| `python-docx` | 1.2.0 | `openpyxl` | 3.1.5 |
| `python-pptx` | 1.0.2 | `lxml` | 6.2.1 |
| `matplotlib` | 3.11.2 | `networkx` | 3.7 |
| `numpy` | 2.5.5 | `Pillow` | 13.0.0 |
| `PySide6` | 6.12.0 | `PySide6_Addons` | 6.12.0 |
| `PySide6_Essentials` | 6.12.0 | `PySide6_Pdf` | 6.12.0.140 |
| `PySide6_WebEngine` | 6.12.0.140 | `reportlab` | 5.1.2 |
| `XlsxWriter` | 3.3.6 | `contourpy` | 1.4.0 |
| `cycler` | 0.12.1 | `fonttools` | 4.69.1 |
| `kiwisolver` | 1.5.1 | `packaging` | 26.4 |
| `pyparsing` | 3.3.3 | `python-dateutil` | 4.0.0 |
| `et-xmlfile` | 2.0.0 | `typing_extensions` | 4.16.0 |
| `shiboken6` | 6.12.0 | `tzdata` | 2026.6 |
| `charset-normalizer` | 3.5.3 |  |  |

La lista exacta de instalación está en [`../../requirements-source.txt`](../../requirements-source.txt). Las herramientas de pruebas usan otro archivo, `requirements-source-tests.txt`; no forman parte de las 31 dependencias de runtime.

<a id="almacenamiento-ejecucion"></a>
## Almacenamiento y ejecución

`scripts\run_source_windows.cmd` establece `ELOWEN_DATA_DIR` en `%LOCALAPPDATA%\Elowen\source-data` por defecto. Puede elegir otra carpeta nueva y escribible antes de iniciar:

```cmd
set "ELOWEN_SOURCE_DATA_DIR=%LOCALAPPDATA%\Elowen\mi-demo-sintetica"
scripts\run_source_windows.cmd
```

El directorio de datos se mantiene fuera del código fuente y persiste entre sesiones. **No** apunte `ELOWEN_SOURCE_DATA_DIR` a investigaciones existentes, a `workspace`, a `datasets`, ni a una ubicación de evidencia preservada. Use una carpeta nueva para cada demostración sintética.

<a id="uso-sin-conexion"></a>
## Uso sin conexión

La instalación requiere una descarga inicial de las dependencias. Tras instalar y confirmar `pip check`, el inicio y el procesamiento forense son locales; el mapa Natural Earth y los catálogos de interfaz son recursos empaquetados/locales. Elowen no necesita consultar mapas en línea ni abrir enlaces de evidencia para analizar ubicaciones. El uso offline no amplía los formatos o variantes de códec declarados en [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="solucion-problemas"></a>
## Solución de problemas

| Mensaje o síntoma | Comprobación y solución |
|---|---|
| `CPython 3.12 x64 is required` | Confirme que el intérprete sea CPython, versión 3.12 y 64 bits: `"%ELOWEN_PYTHON%" -c "import struct,sys; print(sys.implementation.name,sys.version,struct.calcsize('P')*8)"`. |
| `ELOWEN_PYTHON does not point to an existing interpreter` | En CMD, use `set "ELOWEN_PYTHON=C:\ruta\python.exe"`; no ponga comillas dentro del valor. Abra una consola nueva si cambió la variable a nivel del sistema. |
| El instalador dice que `.venv` es inválido | El instalador no lo modifica. Cierre procesos que utilicen ese entorno; en una copia de trabajo, inspecciónelo y renómbrelo manualmente solo si ya no lo necesita. Luego vuelva a ejecutar el instalador para crear otro entorno. No haga esto dentro del staging verificado. |
| `py` no encuentra Python 3.12 y `uv` tampoco está disponible | Configure `ELOWEN_PYTHON` o instale/active el launcher `py` o `uv` aprobado para ese equipo. |
| Falla `pip install` o no hay wheel compatible | Revise conexión e índice de paquetes. El instalador exige wheels y no compila dependencias desde código fuente; no cambie pins para sortear el error. |
| `pip check` informa dependencias rotas | Conserve la salida completa. No continúe como si el entorno estuviera listo; reconstruya un entorno virtual limpio en una copia de trabajo y repita la instalación fijada. |
| No se crea el directorio de datos | Elija una carpeta nueva con permisos de escritura en `ELOWEN_SOURCE_DATA_DIR`; evite carpetas de solo lectura y datos de otra investigación. |
| La aplicación abre pero no presenta resultados | Seleccione un caso, incorpore evidencia sintética y siga el flujo de copia verificada y análisis. Consulte el [Manual de usuario](USER_MANUAL.md). |

<a id="referencias-capturas"></a>
## Referencias y capturas

- Instalación fuente extendida: [`../SOURCE_INSTALL_WINDOWS.md`](../SOURCE_INSTALL_WINDOWS.md).
- Límites de formatos: [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).
- Cumplimiento y límites académicos: [`../ACADEMIC_COMPLIANCE.md`](../ACADEMIC_COMPLIANCE.md).

<!-- Captura pendiente: CMD mostrando instalación desde copia de trabajo, sin exponer rutas personales. -->

---

**Estado documental:** la instalación fuente y los 31 pins fueron validados localmente según resultados comunicados por la usuaria. El alcance del consentimiento comunicado consta en PUBLICATION_CONSENT_RECORD.md. El portátil R5.4.5 permanece restringido a uso interno; la redistribución binaria pública está bloqueada.
