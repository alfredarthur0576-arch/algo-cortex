@echo off
REM ============================================================
REM  ALgO-CORTEX - start the dashboard WITHOUT starting the
REM  scanner.
REM
REM  Why this exists:
REM    python run.py is the full launcher, and it calls
REM    get_scanner().start() before serving. That is correct for
REM    normal use, but it means opening the dashboard also starts
REM    analysis. This script serves the API and dashboard only, so
REM    you can inspect state without anything scanning.
REM
REM  Nothing here arms the bot or enables paper trading.
REM  Use run.py when you actually want it scanning.
REM ============================================================

cd /d "%~dp0"

echo.
echo   Starting ALgO-CORTEX dashboard (scanner NOT started)...
echo   Dashboard: http://127.0.0.1:8000
echo.
echo   Close this window, or press Ctrl+C, to stop.
echo.

python -u -c "import sys; sys.path.insert(0,'.'); from server import serve; serve()"

echo.
echo   Server stopped.
pause
