@echo off
setlocal

set "SCRIPT_DIR=%~dp0"
set "PY_SCRIPT=%SCRIPT_DIR%stream_logcat.py"

if not exist "%PY_SCRIPT%" (
    echo [ERROR] Script not found: "%PY_SCRIPT%"
    pause
    exit /b 1
)

where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [ERROR] Python not found in PATH.
    pause
    exit /b 1
)

set "OUT_DIR=%SCRIPT_DIR%logcat_streams"

echo ============================================================
echo   Quick Logcat Stream Recorder (Close window to stop)
echo ============================================================
echo Output dir: %OUT_DIR%
echo.

python "%PY_SCRIPT%" -o "%OUT_DIR%" %*

endlocal