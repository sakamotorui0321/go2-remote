@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\start-arm.ps1" %*
if errorlevel 1 pause
