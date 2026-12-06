@echo off
setlocal
python "%~dp0bin\todo-ui" %*
exit /b %ERRORLEVEL%
