@echo off
setlocal
set "GIT_USR_BIN=C:\Program Files\Git\usr\bin"
if exist "%GIT_USR_BIN%\dash.exe" (
    set "PATH=%GIT_USR_BIN%;%PATH%"
    "%GIT_USR_BIN%\dash.exe" "%~dp0bin\todo" %*
    exit /b %ERRORLEVEL%
)
if exist "%GIT_USR_BIN%\sh.exe" (
    set "PATH=%GIT_USR_BIN%;%PATH%"
    "%GIT_USR_BIN%\sh.exe" "%~dp0bin\todo" %*
    exit /b %ERRORLEVEL%
)
sh "%~dp0bin\todo" %*
exit /b %ERRORLEVEL%
