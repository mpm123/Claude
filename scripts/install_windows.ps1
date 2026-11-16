# Run once in an *Administrator* PowerShell from the project folder:
#   powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
# 1) never sleep / hibernate while plugged in   2) start the clipper at logon, restart on crash
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 30
$bat = Join-Path (Resolve-Path "$PSScriptRoot\..") "scripts\run_forever.bat"
$action  = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$bat`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "GTA6 Clipper" -Action $action -Trigger $trigger -Settings $settings -Force
Write-Host "Installed. Also: Settings > Accounts > Sign-in options > turn on automatic sign-in after restart,"
Write-Host "and Settings > Windows Update > Advanced > Active hours, so a reboot logs back in and restarts it."
