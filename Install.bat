@echo off
setlocal

title Game Video Controller - Installer

cd /d "%~dp0"

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Installer\install.ps1"

set "RESULT=%ERRORLEVEL%"

echo.
pause

exit /b %RESULT%