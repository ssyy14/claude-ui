@echo off
title Claude UI
cd /d "%~dp0"
echo Starting Claude UI...
echo.
python server.py %*
echo.
echo Claude UI shut down. Press any key to close.
pause >nul
