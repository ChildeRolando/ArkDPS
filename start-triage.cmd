@echo off
rem ArkDPS log triage: start the watcher and the model analyser.
rem Close this window or press Ctrl+C to stop.
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title ArkDPS log triage
python "%~dp0tools\log_triage\cli.py" watch %*
exit /b %errorlevel%
