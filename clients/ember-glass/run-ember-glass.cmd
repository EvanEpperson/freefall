@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=%~dp0..\..\.venv-ember\Scripts\pythonw.exe"
if not exist "%PYTHON%" (
  echo Ember Glass is not installed yet.
  echo Right-click install.ps1 and choose Run with PowerShell.
  pause
  exit /b 1
)
start "" "%PYTHON%" -B -m ember_glass.app %*
