@echo off
setlocal DisableDelayedExpansion
"%~dp0..\runtime\python.exe" -I -B -X utf8 -m yeartrace.media.check
set "YT_RC=%errorlevel%"
pause
exit /b %YT_RC%
