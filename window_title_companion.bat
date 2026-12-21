@echo off
setlocal

set "folder=%~dp0"
set "venv=%folder%venv"
set "python=%venv%\Scripts\python.exe"

if not exist "%python%" (
    python -m venv "%venv%"
    if errorlevel 1 exit /b 1
)

"%python%" -c "import pywinctl" >nul 2>nul
if errorlevel 1 (
    "%python%" -m pip install "pywinctl>=0.4.1,<0.5.0"
    if errorlevel 1 exit /b 1
)

"%python%" "%folder%window_title_companion.py" %*
exit /b %errorlevel%
