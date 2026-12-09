@echo off
rem ArkDPS log triage service. Double-click to start the watcher.
rem Ctrl+C in the window, or close it, stops the service.
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
python "%~dp0tools\log_triage\cli.py" watch %*
if errorlevel 1 pause
