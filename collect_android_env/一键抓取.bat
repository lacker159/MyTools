@echo off
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  python3 collect_android_env.py %*
) else (
  python collect_android_env.py %*
)
if errorlevel 1 echo [Error] Capture failed. Check the messages above.
pause
