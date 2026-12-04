@echo off
setlocal
chcp 65001 >nul
set "ARKDPS_TEST_PACKAGE=%~dp0ArkDPS-1.0.0-rc.56-win-x64\ArkDPS"
if exist "%~dp0python\python.exe" set "ARKDPS_TEST_PACKAGE=%~dp0"
if not "%~1"=="" set "ARKDPS_TEST_PACKAGE=%~1"
if not exist "%ARKDPS_TEST_PACKAGE%\python\python.exe" goto missing
if not exist "%~dp0trigger_native_pipe_disconnect.py" goto missing
echo ArkDPS 受控断管验收：只触发一次采集管道断连。
echo 请保持游戏和 ArkDPS 正常采集；工具不会替你重启、停用或重连。
echo.
"%ARKDPS_TEST_PACKAGE%\python\python.exe" -I "%~dp0trigger_native_pipe_disconnect.py" --package-root "%ARKDPS_TEST_PACKAGE%" --disconnect
set "ARKDPS_TEST_EXIT=%ERRORLEVEL%"
echo.
if not "%ARKDPS_TEST_EXIT%"=="0" echo 若提示 Windows error 5，请右键本脚本，以管理员身份运行。
echo 保留本目录的验收结果和采集日志。断管已触发不等于恢复已通过。
pause
exit /b %ARKDPS_TEST_EXIT%
:missing
echo 未找到已解压的 ArkDPS 或配套 Python 脚本。
echo 请把两个工具文件放在 ArkDPS-1.0.0-rc.56-win-x64 文件夹旁边。
pause
exit /b 2
