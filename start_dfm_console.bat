@echo off
chcp 65001 >nul
cd /d "%~dp0"
title DFM Agent - Local Console
echo Starting DFM Agent console (python app.py %*) ...
echo.
python app.py %*
set RC=%ERRORLEVEL%
echo.
if not "%RC%"=="0" echo [DFM] app.py exited abnormally (code %RC%). Check the error above; Python 3 must be in PATH.
echo [DFM] Local console stopped. You can close this window.
pause
