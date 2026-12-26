@echo off
setlocal
REM Launcher: tools\brom-query.cmd <ping|info|query> ...
set "SCRIPT_DIR=%~dp0brom-query"
python "%SCRIPT_DIR%\brom_query.py" %*
exit /b %ERRORLEVEL%
