@echo off
pushd "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
"..\..\驱动程序\.venv\Scripts\python.exe" -B api_server.py
popd
pause
