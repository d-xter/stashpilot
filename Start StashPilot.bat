@echo off
setlocal
title StashPilot
cd /d "%~dp0"

rem A .venv you made yourself goes first. Otherwise the app keeps its own Python in .python:
rem nothing is installed in Windows, and deleting the folder removes all of it.
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m stashpilot
    exit /b
)
rem ready.txt is the list of what is installed: a newer version of the app may need more.
fc /b requirements.txt ".python\ready.txt" >nul 2>&1 && goto run

set "URL=https://www.nuget.org/api/v2/package/python/3.13.17"
set "SHA=dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"
set "SYS=%SystemRoot%\System32"

echo.
echo  First start, or a new version: StashPilot gets what it needs. This takes a few minutes and happens only now.
echo  You do not need to install Python yourself.
echo.
if not exist "stashpilot\__main__.py" goto notunpacked
if exist ".python\tools\python.exe" goto packages

echo  [1/3] Downloading Python...
if not exist ".python" mkdir ".python" || goto failed
"%SYS%\curl.exe" -fL --retry 3 --progress-bar -o ".python\python.zip" "%URL%" || goto failed
"%SYS%\certutil.exe" -hashfile ".python\python.zip" SHA256 | "%SYS%\findstr.exe" /i "%SHA%" >nul || goto damaged
"%SYS%\tar.exe" -xf ".python\python.zip" -C ".python" tools || goto failed
del ".python\python.zip"

:packages
echo  [2/3] Downloading the parts of the app...
".python\tools\python.exe" -s -m pip install --disable-pip-version-check --no-warn-script-location -r requirements.txt || goto failed
echo  [3/3] Checking...
".python\tools\python.exe" -s -c "import stashpilot.ui.window" || goto failed
copy /y requirements.txt ".python\ready.txt" >nul

:run
start "" ".python\tools\pythonw.exe" -s -m stashpilot
exit /b

:notunpacked
echo  Unpack the whole zip file first (right-click it, Extract All), then start this again from there.
goto stop
:damaged
del ".python\python.zip"
echo  The download of Python was damaged. Start this again to retry.
goto stop
:failed
echo.
echo  That did not work. Check your internet connection and start this again.
echo  If it keeps failing, delete the .python folder first. The message above says what went wrong.
:stop
echo.
pause
exit /b 1
