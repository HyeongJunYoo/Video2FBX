@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "MOCAP_POWERSHELL=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if exist "%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe" set "MOCAP_POWERSHELL=%SystemRoot%\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
"%MOCAP_POWERSHELL%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\Start-Mocap.ps1"
if errorlevel 1 (
    echo.
    echo App preparation failed. See the message above, then run this file again.
    pause
    exit /b 1
)
endlocal
