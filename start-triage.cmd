@echo off
rem ArkDPS log triage: start the watcher and the model analyser.
rem Close this window or press Ctrl+C to stop.
setlocal
set "ROOT=C:\Users\Roland\source\repos\ArkDPS\.claude\worktrees\disconnect-arch-viewer"
cd /d "%ROOT%"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title ArkDPS log triage
python "%ROOT%\tools\log_triage\cli.py" watch %*
echo.
echo triage stopped. Press any key to close.
pause >nul
