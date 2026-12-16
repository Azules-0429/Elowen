@echo off
setlocal
cd /d "%~dp0.."
set "PYTHONIOENCODING=utf-8"
call ".venv\Scripts\python.exe" -X utf8 "scripts\run_tests.py" %*
set "ELOWEN_TEST_EXIT=%ERRORLEVEL%"
endlocal & exit /b %ELOWEN_TEST_EXIT%
