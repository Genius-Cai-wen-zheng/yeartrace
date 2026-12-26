@echo off
setlocal DisableDelayedExpansion
"%~dp0..\runtime\python.exe" -I -B -X utf8 "%~dp0offline.py" prepare --interactive
set "YT_RC=%errorlevel%"
pause
exit /b %YT_RC%
