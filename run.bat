@echo off
setlocal
cd /d "%~dp0"
set "PY_CONSOLE=%~dp0.venv\Scripts\python.exe"
set "PY_WINDOW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PY_CONSOLE%" set "PY_CONSOLE=python"
if not exist "%PY_WINDOW%" set "PY_WINDOW=pythonw"
if "%~1"=="" (
    start "" "%PY_WINDOW%" "%~dp0run.py"
) else (
    "%PY_CONSOLE%" "%~dp0run.py" %*
)
endlocal
