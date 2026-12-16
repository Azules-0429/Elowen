@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Elowen virtual-environment Python was not found.
  endlocal & exit /b 2
)
".venv\Scripts\python.exe" -m scripts.generate_e_validation_scenarios %*
set "ELOWEN_GENERATOR_EXIT=%ERRORLEVEL%"
endlocal & exit /b %ELOWEN_GENERATOR_EXIT%
