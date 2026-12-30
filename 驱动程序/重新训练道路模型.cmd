@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" call "安装驱动依赖.cmd"
if errorlevel 1 goto end
".venv\Scripts\python.exe" -B "源代码与说明\road_model.py"
if not errorlevel 1 echo 训练完成，请重新启动服务以加载新模型。
:end
pause
