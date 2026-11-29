@echo off
setlocal
 title CBL Staff Shop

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
if not exist "startup_config.py" (
    echo ERROR: startup_config.py is missing from this folder.
    goto failed
)
if not exist ".env" if not exist ".env.example" (
    echo ERROR: .env.example is missing from this folder.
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

echo [2/3] Checking configuration and the SQLite database...
echo [3/3] Starting Flask after setup completes...
".venv\Scripts\python.exe" "startup_config.py"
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
