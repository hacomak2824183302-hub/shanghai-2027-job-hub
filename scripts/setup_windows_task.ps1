# Windows 每日定时任务一键创建脚本（默认每天 09:00 自动运行）
# 用法：右键 PowerShell -> 执行：
#   powershell -ExecutionPolicy Bypass -File scripts\setup_windows_task.ps1

param(
    [string]$Time = "09:00",
    [string]$TaskName = "Shanghai2027JobMonitor"
)

$batPath = (Resolve-Path (Join-Path $PSScriptRoot "run_monitor.bat")).Path
$action = New-ScheduledTaskAction -Execute $batPath
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "每日自动监控上海外企2027春招官网新岗位并发送邮件提醒" -Force

Write-Host "已创建 Windows 定时任务: $TaskName（每天 $Time 运行）" -ForegroundColor Green
Write-Host "执行文件: $batPath"
Write-Host "查看或删除: 打开「任务计划程序」-> 任务计划程序库 -> $TaskName"
