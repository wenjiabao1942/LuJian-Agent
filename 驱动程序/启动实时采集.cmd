@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" call "安装驱动依赖.cmd"
if errorlevel 1 goto done
".venv\Scripts\python.exe" -B -u "..\后端\SQL数据库\run_live.py" %*
:done
pause
