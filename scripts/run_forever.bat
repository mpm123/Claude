@echo off
REM Keeps the clipper running: restarts it 30 s after any crash.
cd /d "%~dp0\.."
:loop
python -m clipper run
echo clipper exited with %ERRORLEVEL%, restarting in 30 seconds...
timeout /t 30 /nobreak >nul
goto loop
