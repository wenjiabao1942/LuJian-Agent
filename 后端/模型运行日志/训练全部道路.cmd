@echo off
chcp 65001 >nul
if /I "%~1"=="--segments" goto legacy
call "%~dp0..\..\驱动程序\重新训练道路模型.cmd"
exit /b %errorlevel%
:legacy
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m traffic_predictor train
pause
