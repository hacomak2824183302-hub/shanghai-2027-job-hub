@echo off
chcp 65001 >nul
cd /d "%~dp0.."
set "PY_EXE=C:\Users\10217\AppData\Local\Programs\Python\Python311\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"
"%PY_EXE%" monitor\monitor.py --use-playwright >> monitor\state\windows_task.log 2>&1
