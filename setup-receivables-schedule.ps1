$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
if ((Get-TimeZone).Id -ne 'India Standard Time') { throw 'This local schedule requires India Standard Time.' }
$receivablesTaskName = 'SVNT Finance Receivables'
$receivablesExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$receivablesRunner = Join-Path $PSScriptRoot 'scripts\run-receivables-mail.ps1'
$receivablesArguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "' + $receivablesRunner + '" -Deliver -PrepareDrafts'
$receivablesExisting = Get-ScheduledTask -TaskName $receivablesTaskName -ErrorAction SilentlyContinue
if ($receivablesExisting -and ($receivablesExisting.Actions.Count -ne 1 -or $receivablesExisting.Actions[0].Execute -ne $receivablesExe -or $receivablesExisting.Actions[0].Arguments -ne $receivablesArguments)) { throw 'Another task uses this name. Review it before changing it.' }
$receivablesAction = New-ScheduledTaskAction -Execute $receivablesExe -Argument $receivablesArguments -WorkingDirectory $PSScriptRoot
$receivablesTrigger = New-ScheduledTaskTrigger -Daily -At '09:30'
$receivablesUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$receivablesPrincipal = New-ScheduledTaskPrincipal -UserId $receivablesUser -LogonType Interactive -RunLevel Limited
$receivablesSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$receivablesTask = New-ScheduledTask -Action $receivablesAction -Trigger $receivablesTrigger -Principal $receivablesPrincipal -Settings $receivablesSettings -Description 'Friday internal summary, due-date reminders, five-day overdue follow-ups; local customer draft preparation only. No automatic customer sending.'
$receivablesTask.Settings.Enabled = $false
Register-ScheduledTask -TaskName $receivablesTaskName -InputObject $receivablesTask -Force | Out-Null
Write-Host 'Daily 09:30 IST receivables task installed DISABLED. No task run, mail sent, Outlook draft saved or pause changed.'
