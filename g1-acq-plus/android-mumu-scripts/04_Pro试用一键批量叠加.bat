@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Pro 试用一键批量叠加（18 SKU 一次搞定）

echo ============================================================
echo   Pro 试用一键批量叠加
echo ============================================================
echo.
echo   查询 18 个候选 SKU，把全部 $0 免费 offer
echo   塞进同一个 Play 收银台，点一次订阅全部叠上。
echo.
echo   应付金额必须是 US$0.00，非 0 元一律不点。
echo ============================================================
echo.

where python >nul 2>nul
if %errorlevel%==0 (
    python g1stack.py --batch --wait 60
    goto :end
)
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 g1stack.py --batch --wait 60
    goto :end
)
echo [X] Python not found. Install Python 3.9+ first.

:end
echo.
pause
