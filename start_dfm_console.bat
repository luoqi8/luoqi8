@echo off
chcp 65001 >nul
cd /d "%~dp0"
title DFM Agent - Local Console
echo Starting DFM Agent console (python app.py %*) ...
echo.
python app.py %*
if errorlevel 1 (
  echo.
  echo [DFM] app.py exited abnormally. Make sure Python 3 is in PATH.
  pause
)
