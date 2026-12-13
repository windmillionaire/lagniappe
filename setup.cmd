@echo off
setlocal EnableExtensions

cd /d "%~dp0"
set "LAGNIAPPE_VENV_DIR=%~dp0venv"
set "LAGNIAPPE_VENV_PYTHON=%~dp0venv\Scripts\python.exe"

if not exist "%LAGNIAPPE_VENV_PYTHON%" goto prepare_environment

"%LAGNIAPPE_VENV_PYTHON%" -E -c "import pathlib, sys; base=str(pathlib.Path(sys.base_prefix)).lower(); unsafe='google-cloud-sdk' in base and 'bundledpython' in base; raise SystemExit(42 if unsafe else 43 if sys.version_info[:2] != (3, 15) else 0)" >nul 2>nul
if "%errorlevel%"=="43" goto wrong_environment_version
if "%errorlevel%"=="42" goto replace_cloud_sdk_environment
if errorlevel 1 goto environment_failed
goto run_setup


:wrong_environment_version
echo This checkout's venv must use Python 3.15.
echo Delete the existing venv directory (or move it outside this checkout), then rerun .\setup.cmd to create it with Python 3.15.
exit /b 1

:replace_cloud_sdk_environment
echo Replacing Lagniappe's generated Python environment...
rmdir /s /q "%LAGNIAPPE_VENV_DIR%"
if exist "%LAGNIAPPE_VENV_DIR%" goto environment_failed

:prepare_environment
echo Preparing Lagniappe's isolated Python environment...
set "LAGNIAPPE_BOOTSTRAP_PYTHON="
set "LAGNIAPPE_PY_LAUNCHER=-3.15"

:try_python_launcher
where py >nul 2>nul
if errorlevel 1 goto try_local_python
py %LAGNIAPPE_PY_LAUNCHER% -E -c "import pathlib, sys; base=str(pathlib.Path(sys.base_prefix)).lower(); unsafe='google-cloud-sdk' in base and 'bundledpython' in base; raise SystemExit(sys.version_info[:2] != (3, 15) or unsafe)" >nul 2>nul
if not errorlevel 1 goto create_with_launcher

:try_local_python
if exist "%LOCALAPPDATA%\Programs\Python\Python315\python.exe" (
    set "LAGNIAPPE_BOOTSTRAP_PYTHON=%LOCALAPPDATA%\Programs\Python\Python315\python.exe"
    goto create_with_path
)

:try_python
where python >nul 2>nul
if errorlevel 1 goto try_python3
python -E -c "import pathlib, sys; base=str(pathlib.Path(sys.base_prefix)).lower(); unsafe='google-cloud-sdk' in base and 'bundledpython' in base; raise SystemExit(sys.version_info[:2] != (3, 15) or unsafe)" >nul 2>nul
if not errorlevel 1 goto create_with_python

:try_python3
where python3 >nul 2>nul
if errorlevel 1 goto install_python
python3 -E -c "import pathlib, sys; base=str(pathlib.Path(sys.base_prefix)).lower(); unsafe='google-cloud-sdk' in base and 'bundledpython' in base; raise SystemExit(sys.version_info[:2] != (3, 15) or unsafe)" >nul 2>nul
if not errorlevel 1 goto create_with_python3

:install_python
where winget >nul 2>nul
if errorlevel 1 goto missing_python
echo.
set "LAGNIAPPE_INSTALL_PYTHON="
set /p "LAGNIAPPE_INSTALL_PYTHON=? Install standalone Python 3.15 for this Windows user now [Y/n] "
if /i "%LAGNIAPPE_INSTALL_PYTHON%"=="n" goto missing_python
winget install --id Python.Python.3.15 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity
if errorlevel 1 goto python_install_failed
set "LAGNIAPPE_BOOTSTRAP_PYTHON=%LOCALAPPDATA%\Programs\Python\Python315\python.exe"
if exist "%LAGNIAPPE_BOOTSTRAP_PYTHON%" goto create_with_path
for /f "tokens=2,*" %%A in ('reg query "HKCU\Software\Python\PythonCore\3.15\InstallPath" /ve 2^>nul ^| findstr /i "REG_SZ"') do set "LAGNIAPPE_BOOTSTRAP_PYTHON=%%Bpython.exe"
if defined LAGNIAPPE_BOOTSTRAP_PYTHON if exist "%LAGNIAPPE_BOOTSTRAP_PYTHON%" goto create_with_path
goto python_install_failed

:missing_python
echo.
echo [X] Lagniappe requires standalone Python 3.15
echo Install Python from https://www.python.org/downloads/windows/ and run
echo .\setup.cmd again.
exit /b 1

:python_install_failed
echo.
echo [X] WinGet could not install or locate Python 3.15
echo Install Python from https://www.python.org/downloads/windows/ and run
echo .\setup.cmd again.
exit /b 1

:create_with_path
"%LAGNIAPPE_BOOTSTRAP_PYTHON%" -E -m venv "%~dp0venv"
if errorlevel 1 goto environment_failed
goto check_environment

:create_with_launcher
py %LAGNIAPPE_PY_LAUNCHER% -E -m venv "%~dp0venv"
if errorlevel 1 goto environment_failed
goto check_environment

:create_with_python
python -E -m venv "%~dp0venv"
if errorlevel 1 goto environment_failed
goto check_environment

:create_with_python3
python3 -E -m venv "%~dp0venv"
if errorlevel 1 goto environment_failed

:check_environment
"%LAGNIAPPE_VENV_PYTHON%" -E -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 15))" >nul 2>nul
if errorlevel 1 goto wrong_environment_version
if not exist "%LAGNIAPPE_VENV_PYTHON%" goto environment_failed
"%LAGNIAPPE_VENV_PYTHON%" -E -c "import sys; paths=[str(path).lower() for path in sys.path]; raise SystemExit(any('google-cloud-sdk' in path and 'bundledpython' in path for path in paths))" >nul 2>nul
if errorlevel 1 goto contaminated_environment
echo [OK] Lagniappe's isolated Python environment is ready
echo.
goto run_setup

:contaminated_environment
echo.
echo [X] The new Python environment could not be isolated
echo Install or repair standalone Python, then run .\setup.cmd again.
exit /b 1

:environment_failed
echo.
echo [X] Python could not create Lagniappe's isolated environment
echo Repair or reinstall standalone Python, then run .\setup.cmd again.
exit /b 1

:run_setup
"%LAGNIAPPE_VENV_PYTHON%" -E -m installer %*
exit /b %errorlevel%
