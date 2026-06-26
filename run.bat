@echo off
title Matrix TikTok-Douyin Downloader
echo --------------------------------------------------
echo      MATRIX MEDIA TOOLKIT - TIKTOK & DOUYIN
echo --------------------------------------------------
echo [1/2] Dang kiem tra va tu dong cai dat cac thu vien phu thuoc...
pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [LOI] Khong the cai dat cac thu vien. Vui long kiem tra lai ket noi mang hoac Python.
    pause
    exit /b %errorlevel%
)

echo [2/2] Dang khoi chay giao dien Matrix TikTok-Douyin...
python gui.py
if %errorlevel% neq 0 (
    echo.
    echo [LOI] Co loi xay ra khi chay ung dung GUI.
    pause
)
