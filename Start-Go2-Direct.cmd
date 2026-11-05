@echo off
if not "%~1"=="" goto manual
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0deploy\open-direct.ps1"
exit /b %errorlevel%
:manual
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\start-direct.ps1" %*
pause
