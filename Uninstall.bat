@echo off
setlocal

title Game Video Controller - Uninstaller

cd /d "%~dp0"

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Installer\uninstall.ps1"

set "RESULT=%ERRORLEVEL%"

echo.
pause

exit /b %RESULT%