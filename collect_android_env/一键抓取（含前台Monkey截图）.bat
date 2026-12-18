@echo off
cd /d "%~dp0"
echo Running random touches on the foreground app. Screenshots may contain private data.
where python >nul 2>nul
if errorlevel 1 (
  python3 collect_android_env.py --screens %*
) else (
  python collect_android_env.py --screens %*
)
if errorlevel 1 echo [Error] Capture failed. Check the messages above.
pause
