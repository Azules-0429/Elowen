@echo off
setlocal
pushd "%~dp0.."
if errorlevel 1 (
    echo ERROR: Could not enter the Elowen project directory.
    endlocal & exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Elowen virtual environment Python was not found at .venv\Scripts\python.exe.
    popd
    endlocal & exit /b 1
)
call ".venv\Scripts\python.exe" -m scripts.generate_synthetic_documents %*
set "ELOWEN_DOCUMENT_GENERATOR_EXIT=%ERRORLEVEL%"
popd
endlocal & exit /b %ELOWEN_DOCUMENT_GENERATOR_EXIT%
