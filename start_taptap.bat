@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  Phigros Analyzer - TapTap login import (web page)
echo  A local page will open in your browser. Click the button to authorize.
echo  iPhone / Android: scan the QR on the page over the same Wi-Fi.
echo ============================================================
echo.
where python >nul 2>nul
if %errorlevel%==0 (
    python main.py --taptap --web --lan -o out %*
) else (
    py -3 main.py --taptap --web --lan -o out %*
)
echo.
echo If an error appears above, please copy or screenshot it.
pause
