@echo off
setlocal
 title CBL Staff Shop

@REM   get port from .env file if set, otherwise use default 5000
set "PORT=5000"
if exist ".env" (
    for /f "usebackq tokens=1,2 delims==" %%A in (".env") do (
        if "%%A"=="PORT" set "PORT=%%B"
    )
)

rem Place this file beside requirements.txt, init_config.py and wsgi.py.
pushd "%~dp0"
if errorlevel 1 exit /b 1

if not exist "requirements.txt" (
    echo ERROR: requirements.txt is missing. Place this BAT in your project folder.
    goto failed
)
if not exist "init_config.py" (
    echo ERROR: init_config.py is missing from this folder.
    goto failed
)
if not exist "wsgi.py" (
    echo ERROR: wsgi.py is missing from this folder.
    goto failed
)
if not exist ".env" (
    echo ERROR: Configure your private .env file in this folder before starting.
    goto failed
)

if exist ".venv\Scripts\python.exe" goto install

echo Creating the project virtual environment...
where py >nul 2>&1
if errorlevel 1 (
    python -m venv ".venv"
) else (
    py -3 -m venv ".venv"
)
if errorlevel 1 goto failed
if not exist ".venv\Scripts\python.exe" goto failed

:install
echo [1/3] Installing dependencies, including timezone data...
".venv\Scripts\python.exe" -m pip install -r "requirements.txt" tzdata
if errorlevel 1 goto failed

echo [2/3] Initializing missing configuration secrets...
".venv\Scripts\python.exe" "init_config.py"
if errorlevel 1 goto failed

echo [3/3] Starting Flask at http://127.0.0.1:%PORT%
echo Keep this window open. Press Ctrl+C to stop the server.
".venv\Scripts\python.exe" -m flask --app wsgi run --port %PORT%
if errorlevel 1 goto failed

popd
endlocal
exit /b 0

:failed
echo.
echo Startup stopped. Review the error above before trying again.
pause
popd
endlocal
exit /b 1
