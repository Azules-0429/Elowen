# Elowen R5.4.5 — Windows x64 source installation

This guide covers Elowen's source mode on Windows x64. It does not authorize source publication or binary distribution.

## Contents

- [Validation status and delivery modes](#validation-status)
- [Requirements](#requirements)
- [Automated installation](#automated-installation)
- [INC-VAL-004 resolution](#inc-val-004)
- [Manual installation](#manual-installation)
- [Pinned dependencies](#pinned-dependencies)
- [Storage and launching](#storage-and-launching)
- [Offline use](#offline-use)
- [Troubleshooting](#troubleshooting)
- [References and screenshots](#references-and-screenshots)

<a id="validation-status"></a>
## Validation status and delivery modes

| Mode | Status | Scope |
|---|---|---|
| Source installation | Locally validated according to results reported by the user: CPython 3.12.15 x64, `ELOWEN_PYTHON`, exit code 0, 31 dependencies installed, and `pip check` with no conflicts. An earlier validation separately reported eight initial UI checks passing. | These results are not a full-suite run or acceptance on every Windows computer. |
| R5.4.5 portable distribution | Exists for internal use and private acceptance. | Do not redistribute publicly. Public binary redistribution remains blocked. |
| Source publication | Academic source candidate. | Scope documented by reported consent and PUBLICATION_STATUS.md. |

<a id="requirements"></a>
## Requirements

- 64-bit Windows and **CPython 3.12 x64**. No minimum CPU, memory, or disk requirement has been established.
- A clean source package. The verified staging contains no virtual environment; install from a separate working copy. Creating `.venv` changes that working copy, so do not use the verified staging folder as the execution directory.
- Internet access during installation to download pinned wheels from the configured package index. After installation, the application processes data locally and its map and UI resources are local.
- Office, VLC, FFmpeg, FFprobe, ExifTool, and administrator privileges are not required.

<a id="automated-installation"></a>
## Automated installation

Open **CMD**, not PowerShell, at the root of a working copy of the source. The installer uses an existing `.venv` only when it is a valid CPython 3.12 x64 virtual environment with `pip`. If none exists, it looks in this order: `ELOWEN_PYTHON`, the `py -3.12` launcher, then `uv`. An invalid `.venv` is not replaced automatically.

To select an interpreter explicitly:

```cmd
set "ELOWEN_PYTHON=C:\path\to\Python312\python.exe"
scripts\install_source_windows.cmd
```

The value must point to the CPython 3.12 x64 `python.exe`; do not put quotes inside the value. If a valid `.venv` already exists in the working copy, it takes priority and is used.

Without `ELOWEN_PYTHON`, the installer uses `py -3.12` when available, then falls back to `uv` with `uv venv --python 3.12`. It installs wheels only (`--only-binary=:all:`), runs `pip check`, and returns a nonzero code if a check fails.

```cmd
scripts\install_source_windows.cmd
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
```

<a id="inc-val-004"></a>
### INC-VAL-004 resolution

The reported issue was that installation could fail when `py` was unavailable even though CPython 3.12 x64 could be selected explicitly. The updated installer accepts `ELOWEN_PYTHON`, `py -3.12`, or `uv`, checks version and architecture, installs the 31 pinned distributions, and runs `pip check`. The clean install using `ELOWEN_PYTHON` (exit code 0, 31 packages, no conflicts) was reported by the user; it is not presented as a pytest run.

<a id="manual-installation"></a>
## Manual installation

In CMD at the working-copy root, create `.venv` using one of these options:

```cmd
py -3.12 -m venv .venv
```

Or with an explicit interpreter:

```cmd
"%ELOWEN_PYTHON%" -m venv .venv
```

Or with uv:

```cmd
uv venv --python 3.12 .venv
```

Install the runtime dependencies and check the environment:

```cmd
.venv\Scripts\python.exe -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-source.txt
.venv\Scripts\python.exe -m pip check
scripts\run_source_windows.cmd
```

Avoid upgrading packages individually: the requirements file pins the set of 31 distributions observed for this installation. Pins fix versions but do not include wheel hashes; they are not a cryptographic artifact lock by themselves.

<a id="pinned-dependencies"></a>
### Pinned dependencies

| Package | Version | Package | Version |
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

The authoritative installation list is [`../../requirements-source.txt`](../../requirements-source.txt). Test tools use a separate file, `requirements-source-tests.txt`; they are not part of the 31 runtime dependencies.

<a id="storage-and-launching"></a>
## Storage and launching

By default, `scripts\run_source_windows.cmd` sets `ELOWEN_DATA_DIR` to `%LOCALAPPDATA%\Elowen\source-data`. Choose another new writable directory before launching if needed:

```cmd
set "ELOWEN_SOURCE_DATA_DIR=%LOCALAPPDATA%\Elowen\my-synthetic-demo"
scripts\run_source_windows.cmd
```

The data directory is separate from the source tree and persists between sessions. Do **not** point `ELOWEN_SOURCE_DATA_DIR` at an existing investigation, `workspace`, `datasets`, or preserved evidence. Use a new directory for each synthetic demonstration.

<a id="offline-use"></a>
## Offline use

Installation requires an initial dependency download. After installation and a successful `pip check`, startup and forensic processing are local; Natural Earth map data and UI catalogs are local resources. Elowen does not need online map services or to open evidence links to review locations. Offline use does not expand the supported formats or codec variants listed in [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).

<a id="troubleshooting"></a>
## Troubleshooting

| Message or symptom | Check and response |
|---|---|
| `CPython 3.12 x64 is required` | Confirm interpreter identity, version, and bitness: `"%ELOWEN_PYTHON%" -c "import struct,sys; print(sys.implementation.name,sys.version,struct.calcsize('P')*8)"`. |
| `ELOWEN_PYTHON does not point to an existing interpreter` | In CMD use `set "ELOWEN_PYTHON=C:\path\to\python.exe"`; do not place quotes inside the value. Open a new shell if the environment variable changed at system level. |
| Installer reports an invalid `.venv` | The installer leaves it unchanged. Close processes using that environment; inspect and rename it manually only if it is no longer needed, in a working copy. Then rerun the installer to create another environment. Do not do this in the verified staging folder. |
| `py` cannot find Python 3.12 and `uv` is unavailable | Set `ELOWEN_PYTHON` or install/enable the approved `py` launcher or `uv` for that computer. |
| `pip install` fails or no compatible wheel is available | Check network access and the configured package index. The installer requires wheels and will not build dependencies from source; do not change pins to bypass the error. |
| `pip check` reports broken requirements | Keep the complete output. Do not treat the environment as ready; rebuild a clean virtual environment in a working copy and repeat the pinned installation. |
| Data directory cannot be created | Set `ELOWEN_SOURCE_DATA_DIR` to a new writable path; avoid read-only paths and another investigation's data. |
| The application opens but shows no results | Select a case, import synthetic evidence, then follow the verified-copy and analysis workflow. See the [User Manual](USER_MANUAL.md). |

<a id="references-and-screenshots"></a>
## References and screenshots

- Extended source-install notes: [`../SOURCE_INSTALL_WINDOWS.md`](../SOURCE_INSTALL_WINDOWS.md).
- Format limits: [`../SUPPORTED_FORMATS.md`](../SUPPORTED_FORMATS.md).
- Academic compliance and limitations: [`../ACADEMIC_COMPLIANCE.md`](../ACADEMIC_COMPLIANCE.md).

<!-- Screenshot placeholder: CMD showing installation from a working copy, with personal paths hidden. -->

---

**Document status:** source installation and the 31 pins were locally validated according to results reported by the user. The scope of reported consent is documented in PUBLICATION_CONSENT_RECORD.md. The R5.4.5 portable package remains internal-use only; public binary redistribution is blocked.
