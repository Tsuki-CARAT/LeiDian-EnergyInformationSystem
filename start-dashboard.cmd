@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo Missing Python environment. See dashboard\README.md
  pause
  exit /b 1
)
if not exist "dashboard\dist\index.html" (
  if not exist "dashboard\node_modules\vite\bin\vite.js" (
    call npm --prefix dashboard ci
    if errorlevel 1 goto failed
  )
  call npm --prefix dashboard run build
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m scripts.serve_dashboard --port 8876 --open
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1
