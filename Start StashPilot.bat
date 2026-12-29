@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo First start: installing, this takes a few minutes...
    py -3 -m venv .venv || goto failed
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto failed
)
start "" ".venv\Scripts\pythonw.exe" -m stashpilot
exit /b

:failed
echo Installing did not work. Is Python 3.13 installed?
echo Delete the .venv folder before you try again.
pause
