@echo off
rem Katib: check the install, start Ollama (if installed) and the web interface
rem on http://127.0.0.1:7860. Close this window or press Ctrl+C to stop Katib.
rem Options: -Port 7870  -NoBrowser  -Lang fr
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_katib.ps1" %*
set "KATIB_CODE=%ERRORLEVEL%"
if not "%KATIB_CODE%"=="0" pause
exit /b %KATIB_CODE%
