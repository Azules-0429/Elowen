@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

set "PY=%CD%\.venv\Scripts\python.exe"
if exist "%PY%" goto validate_project_venv

if defined ELOWEN_PYTHON goto use_explicit_python

where py >nul 2>nul
if not errorlevel 1 (
  py -3.12 -c "import struct,sys; raise SystemExit(0 if sys.implementation.name == 'cpython' and sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
  if not errorlevel 1 (
    py -3.12 -m venv .venv || exit /b 2
    goto validate_project_venv
  )
)

where uv >nul 2>nul
if not errorlevel 1 (
  uv venv --python 3.12 .venv || exit /b 2
  goto validate_project_venv
)

echo ERROR: Python 3.12 x64 was not found. Set ELOWEN_PYTHON to its python.exe path, install the py launcher, or install uv.
exit /b 2

:use_explicit_python
if not exist "%ELOWEN_PYTHON%" (
  echo ERROR: ELOWEN_PYTHON does not point to an existing interpreter.
  exit /b 2
)
"%ELOWEN_PYTHON%" -c "import struct,sys; raise SystemExit(0 if sys.implementation.name == 'cpython' and sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
if errorlevel 1 (
  echo ERROR: ELOWEN_PYTHON must be CPython 3.12 x64.
  exit /b 2
)
"%ELOWEN_PYTHON%" -m venv .venv || exit /b 2

:validate_project_venv
"%PY%" -c "import struct,sys; raise SystemExit(0 if sys.implementation.name == 'cpython' and sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 and sys.prefix != sys.base_prefix else 1)"
if errorlevel 1 (
  echo ERROR: Existing .venv is not CPython 3.12 x64. It was left unchanged; remove or repair it manually before retrying.
  exit /b 2
)
"%PY%" -m pip --version >nul 2>nul
if errorlevel 1 (
  echo ERROR: Existing .venv has no usable pip and was left unchanged.
  exit /b 2
)

"%PY%" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements-source.txt || exit /b 3
"%PY%" -m pip check || exit /b 3

echo Source runtime installed in .venv.
echo This fetches pinned dependencies from the configured package index; it does not bundle or redistribute their wheels.
echo PyAV/FFmpeg provenance is still under review. See packaging\R5.4.5_PORTABLE_PROVENANCE_OPTIONS.md.
exit /b 0
