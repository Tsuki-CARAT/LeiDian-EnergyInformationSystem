@echo off
setlocal
title Atlas local - 8876
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv\Scripts\python.exe - see dashboard\README.md
  goto failed
)
".venv\Scripts\python.exe" -m scripts.start_atlas local %*
if not errorlevel 1 exit /b 0
:failed
if /i not "%~1"=="--no-open" pause
exit /b 1
