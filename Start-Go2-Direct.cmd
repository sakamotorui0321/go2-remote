@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0deploy\start-direct.ps1" %*
pause
