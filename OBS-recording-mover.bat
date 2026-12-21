@echo off
setlocal

REM Get the folder of this script
set "folder=%~dp0"
set "venv=%folder%venv"
set "python=%venv%\Scripts\python.exe"

REM Create virtual environment if it doesn't exist
if not exist "%python%" (
    python -m venv "%venv%"
    if errorlevel 1 exit /b 1
)

REM Install dependencies only when they're missing or unusable
"%python%" -c "import obsws_python, pywinctl" >nul 2>nul
if errorlevel 1 (
    "%python%" -m pip install -r "%folder%requirements.txt"
    if errorlevel 1 exit /b 1
)

REM Run the Python script with all arguments
"%python%" "%folder%OBS-recording-mover.py" %*
exit /b %errorlevel%
