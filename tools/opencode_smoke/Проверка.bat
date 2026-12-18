@echo off
setlocal
cd /d "%~dp0"
"runtime\python\python.exe" -X utf8 tools\opencode_smoke.py
set "RC=%ERRORLEVEL%"
echo Exit code: %RC%
pause
exit /b %RC%
