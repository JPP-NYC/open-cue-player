@echo off
rem Open Cue Player launcher for Windows (untested so far).
rem For video, put libmpv-2.dll next to this file (see README).
cd /d "%~dp0"
set "PATH=%~dp0;%PATH%"

if not exist .venv\Scripts\python.exe (
    echo First run: setting up Open Cue Player, one time only...
    py -3 -m venv .venv || python -m venv .venv || (
        echo Python 3 is not installed. Get it from https://www.python.org/downloads/
        pause
        exit /b 1
    )
)
.venv\Scripts\python -c "import sys; sys.exit(sys.version_info < (3, 12))" || (
    echo Open Cue Player needs Python 3.12 or newer. Get it from https://www.python.org/downloads/
    echo Then delete the .venv folder next to this file and run this again.
    pause
    exit /b 1
)
if not exist .venv\.installed (
    .venv\Scripts\python -m pip install --upgrade pip --quiet
    .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
    type nul > .venv\.installed
)
start "" .venv\Scripts\pythonw.exe -m opencue %*
