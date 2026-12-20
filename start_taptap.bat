@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo  Phigros Analyzer - TapTap login import
echo  A TapTap page will open in your browser. Please log in and confirm.
echo ============================================================
echo.
where python >nul 2>nul
if %errorlevel%==0 (
    python main.py --taptap -o out --open %*
) else (
    py -3 main.py --taptap -o out --open %*
)
echo.
echo If an error appears above, please copy or screenshot it.
pause
