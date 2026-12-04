@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto usepython
py -3 scripts\harvest_daily.py %*
goto done
:usepython
where python >nul 2>nul
if errorlevel 1 goto nopython
python scripts\harvest_daily.py %*
goto done
:nopython
echo Python was not found on this computer. Install Python 3 from python.org, then run this file again.
:done
echo.
pause
