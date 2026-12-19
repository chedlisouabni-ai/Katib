@echo off
rem Katib: one-time setup on Windows 10/11 (no administrator rights needed).
rem Options are passed to scripts\bootstrap.ps1, e.g.:
rem   windows-install.cmd -Whisper speed      (smaller transcription model)
rem   windows-install.cmd -Cpu                (no GPU)
rem   windows-install.cmd -Lang fr            (messages en francais)
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1" %*
set "KATIB_CODE=%ERRORLEVEL%"
echo.
pause
exit /b %KATIB_CODE%
