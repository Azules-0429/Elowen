@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: Run scripts\install_source_windows.cmd first.
  exit /b 2
)
if not defined LOCALAPPDATA (
  echo ERROR: LOCALAPPDATA is unavailable; set ELOWEN_SOURCE_DATA_DIR to a new user-writable data directory.
  exit /b 2
)
if not defined ELOWEN_SOURCE_DATA_DIR set "ELOWEN_SOURCE_DATA_DIR=%LOCALAPPDATA%\Elowen\source-data"
if not exist "%ELOWEN_SOURCE_DATA_DIR%" mkdir "%ELOWEN_SOURCE_DATA_DIR%" || exit /b 2
set "ELOWEN_DATA_DIR=%ELOWEN_SOURCE_DATA_DIR%"
"%PY%" main.py %*
set "ELOWEN_EXIT=%ERRORLEVEL%"
endlocal & exit /b %ELOWEN_EXIT%
