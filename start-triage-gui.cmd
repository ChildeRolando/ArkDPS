@echo off
rem ArkDPS log triage: start the local web console.
rem It runs the watcher + model analyser in the same process and opens the
rem browser. Close this window or press Ctrl+C to stop everything.
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title ArkDPS log triage console
python "%~dp0tools\log_triage\gui.py" --open %*
exit /b %errorlevel%
