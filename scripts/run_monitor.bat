@echo off
chcp 65001 >nul
cd /d "%~dp0.."
python monitor\monitor.py >> monitor\state\windows_task.log 2>&1
