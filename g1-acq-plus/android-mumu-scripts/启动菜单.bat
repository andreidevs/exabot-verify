@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Google One Tool - Menu

if not exist "g1menu.py" goto :nofile

where python >nul 2>nul
if %errorlevel%==0 goto :runpy
where py >nul 2>nul
if %errorlevel%==0 goto :runpy3
goto :nopython

:runpy
python "g1menu.py"
goto :end

:runpy3
py -3 "g1menu.py"
goto :end

:nopython
echo.
echo [ERROR] Python not found in PATH.
echo Install Python 3.9+ and tick "Add python.exe to PATH".
goto :end

:nofile
echo.
echo [ERROR] g1menu.py not found next to this bat.

:end
echo.
pause
