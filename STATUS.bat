@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
echo HR-M03: Read current profile
echo.
echo Connect both earbuds to Windows, outside the case.
echo Reads Bluetooth services and the HR profile only; no firmware changes.
echo.
where py >nul 2>nul
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto try_python
py -3 -X utf8 -u "%~dp0updater.py" status %*
set "HRM03_EXIT=%errorlevel%"
goto finish

:try_python
where python >nul 2>nul
if errorlevel 1 goto missing_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul
if errorlevel 1 goto missing_python
python -X utf8 -u "%~dp0updater.py" status %*
set "HRM03_EXIT=%errorlevel%"
goto finish

:missing_python
echo Python 3.10 or later was not found.
echo Official download: https://www.python.org/downloads/windows/
set "HRM03_EXIT=1"

:finish
echo.
if not "%HRM03_EXIT%"=="0" echo If an error occurs, keep the output. Do not start another update.
pause
exit /b %HRM03_EXIT%
