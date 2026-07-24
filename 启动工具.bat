@echo off
chcp 65001 >nul
title OKX BTC-USDT 12 Shichen Query Tool
echo ============================================
echo  OKX BTC-USDT 12 Shichen Query Tool
echo ============================================
echo.
echo Starting service...
echo Browser will open: http://127.0.0.1:8765
echo.
echo Press Ctrl+C to stop
echo ============================================
echo.

cd /d "C:\Users\admin\Desktop\OKX四价查询工具"
start "" "http://127.0.0.1:8765"
python app.py

pause