@echo off
REM Windows-friendly wrapper for the Django test suite.
cd /d "%~dp0\.."
python scripts\run_tests.py %*
exit /b %ERRORLEVEL%
