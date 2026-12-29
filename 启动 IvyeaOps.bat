@echo off
title IvyeaOps
rem Force Python UTF-8 mode so reading UTF-8/中文 config & log files never hits a
rem GBK decode error on 中文 Windows (default code page cp936).
set PYTHONUTF8=1
cd /d "%~dp0server"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Not installed yet. Run the installer first ^(double-click the install .bat^).
  pause
  exit /b 1
)
echo ============================================
echo   Starting IvyeaOps ...
echo   After successful startup, open: http://127.0.0.1:8001
echo   Keep this window open = server running. Close it = stop.
echo ============================================
echo.
".venv\Scripts\python.exe" -m ivyeaops_asgi --host 127.0.0.1 --port 8001
echo.
echo [Server stopped]
echo If you saw WinError 10048, port 8001 is used by another instance. Fix:
echo   Use the stop script for this installation.
pause
