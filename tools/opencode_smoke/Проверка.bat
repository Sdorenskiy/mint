@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 goto python
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto python
py -3 -X utf8 tools\opencode_smoke.py
goto done
:python
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto missing
python -X utf8 tools\opencode_smoke.py
goto done
:missing
echo Approved installed Python 3.10+ is required. Nothing will be installed.
cmd /c exit 1
:done
set "RC=%ERRORLEVEL%"
echo Exit code: %RC%
pause
exit /b %RC%
