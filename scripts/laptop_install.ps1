# Register (or update) the Task Scheduler job that checks every 3 minutes
# while you're logged in. Run once:  powershell -ExecutionPolicy Bypass -File scripts\laptop_install.ps1
# Remove:  Unregister-ScheduledTask -TaskName 'BMS Monitor' -Confirm:$false

$vbs = Join-Path $PSScriptRoot 'laptop_run.vbs'
$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$vbs`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 3)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'BMS Monitor' -Action $action -Trigger $trigger `
    -Settings $settings -Description 'BookMyShow ticket monitor (scripts/laptop_run.ps1)' -Force | Out-Null
Write-Output "Registered 'BMS Monitor': every 3 minutes. Log: $env:LOCALAPPDATA\bms-monitor\bms.log"
