@echo off
chcp 65001 >nul
cd /d "%~dp0"
python audio2qqvoice.py
if errorlevel 1 pause
