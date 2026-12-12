@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title 扫描全部免费试用 SKU（只看不买）

echo ============================================================
echo   扫描 18 个候选 SKU 的免费试用情况
echo   只查询，不拉起收银台，零风险。
echo ============================================================
echo.

where python >nul 2>nul
if %errorlevel%==0 (
    python g1stack.py --batch --dry --wait 60
    goto :end
)
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 g1stack.py --batch --dry --wait 60
    goto :end
)
echo [X] Python not found. Install Python 3.9+ first.

:end
echo.
pause
