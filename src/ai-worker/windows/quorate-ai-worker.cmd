@echo off
rem Quorate AI worker setup for Windows: double-click this file. It asks for administrator rights, then runs
rem quorate-ai-worker.ps1 next to it (scan, drivers, AMD Lemonade Server, join the Quorate).
setlocal
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
  exit /b
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0quorate-ai-worker.ps1" %*
echo.
echo Press a key to close this window.
pause >nul
