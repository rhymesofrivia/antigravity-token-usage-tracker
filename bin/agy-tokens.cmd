@echo off
setlocal
set "SCRIPT=%USERPROFILE%\.gemini\config\plugins\token-usage-tracker\scripts\usage_report.py"

if not exist "%SCRIPT%" (
    echo Error: usage_report.py not found at "%SCRIPT%" 1>&2
    exit /b 1
)

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if %ERRORLEVEL%==0 (
    python "%SCRIPT%" %*
    exit /b %ERRORLEVEL%
)

py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 "%SCRIPT%" %*
    exit /b %ERRORLEVEL%
)

echo Error: Python 3.8+ is required to run agy-tokens. 1>&2
exit /b 1
