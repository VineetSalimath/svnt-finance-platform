param([switch]$PrepareOnly)
$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
Set-Location -LiteralPath $PSScriptRoot
$mailData = Join-Path $PSScriptRoot 'var'
if (-not $PrepareOnly -and (Test-Path -LiteralPath (Join-Path $mailData 'mail-paused'))) {
    throw 'All Finance mail is paused. This setup cannot activate a schedule while paused. Use -PrepareOnly to prepare a disabled task; resume only after explicit authorization.'
}
$mailPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $mailPython)) { throw 'Run this script from the installed Finance platform with its .venv.' }
if ((Get-TimeZone).Id -ne 'India Standard Time') { throw 'This local schedule expects the Windows timezone India Standard Time.' }
$mailProfile = Get-Content -LiteralPath (Join-Path $mailData 'pending-mail.local.json') -Raw | ConvertFrom-Json
$null = [Guid]::Parse($mailProfile.tenant_id)
$null = [Guid]::Parse($mailProfile.client_id)
if (-not $mailProfile.sender) { throw 'Configure the approved sender in var\pending-mail.local.json.' }
$mailTaskName = 'SVNT Finance Pending Billing'
$mailExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$mailRunner = Join-Path $PSScriptRoot 'scripts\run-pending-mail.ps1'
$mailArguments = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "' + $mailRunner + '"'
$mailExisting = Get-ScheduledTask -TaskName $mailTaskName -ErrorAction SilentlyContinue
if ($mailExisting -and ($mailExisting.Actions.Count -ne 1 -or
    $mailExisting.Actions[0].Execute -ne $mailExe -or $mailExisting.Actions[0].Arguments -ne $mailArguments)) {
    throw 'A different task already uses this name. Review it before installing this schedule.'
}
$mailAction = New-ScheduledTaskAction -Execute $mailExe -Argument $mailArguments -WorkingDirectory $PSScriptRoot
$mailTrigger = New-ScheduledTaskTrigger -Daily -At '09:30'
$mailUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$mailPrincipal = New-ScheduledTaskPrincipal -UserId $mailUser -LogonType Interactive -RunLevel Limited
$mailSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$mailTask = New-ScheduledTask -Action $mailAction -Trigger $mailTrigger -Principal $mailPrincipal -Settings $mailSettings -Description 'Internal billing: Friday overview, due-date reminders, overdue every five calendar days. Requires this user signed in.'
# Register disabled so setup never causes an immediate email or missed-run catch-up.
$mailTask.Settings.Enabled = $false
Register-ScheduledTask -TaskName $mailTaskName -InputObject $mailTask -Force | Out-Null
if ($PrepareOnly) { Write-Host 'Daily 09:30 IST task prepared and disabled. Run this script without -PrepareOnly to activate.'; return }
. (Join-Path $PSScriptRoot 'scripts\entra-secret.ps1')
Write-Host ('Pending billing sender: ' + $mailProfile.sender + '. Authorize this mailbox in Exchange before activation.')
$mailSecure = Read-Host 'Reminder app client secret VALUE (hidden; saved encrypted for this Windows user)' -AsSecureString
try {
    Save-SvntEntraSecret -Path (Join-Path $mailData 'credentials\pending-mail-secret.dpapi.json') -TenantId $mailProfile.tenant_id -ClientId $mailProfile.client_id -Secret $mailSecure
}
finally { $mailSecure.Dispose() }
$env:SVNT_DATA_DIR = $mailData
$env:SVNT_ENV = 'local'
$env:SVNT_ENTRA_ENABLED = '0'
Remove-Item Env:SVNT_DB_ENGINE -ErrorAction SilentlyContinue
Remove-Item Env:SVNT_SECRET_KEY -ErrorAction SilentlyContinue
& $mailPython manage.py configure_pending_billing_schedule
if ($LASTEXITCODE -ne 0) { throw 'Could not save reminder rules. The task remains disabled.' }
# First run is tomorrow, preventing activation from sending anything immediately.
$mailTomorrow = (Get-Date).Date.AddDays(1).AddHours(9).AddMinutes(30)
Set-ScheduledTask -TaskName $mailTaskName -Trigger (New-ScheduledTaskTrigger -Daily -At $mailTomorrow) | Out-Null
Enable-ScheduledTask -TaskName $mailTaskName | Out-Null
Write-Host 'Activated: Friday summary, reminders on the due date, overdue follow-ups every 5 calendar days, at 09:30 IST.'
Write-Host 'First scheduled check is tomorrow. Keep this computer on and this Windows user signed in. No email was sent during setup.'
Write-Host 'Restart the Finance server using start-microsoft.ps1 when convenient to load the saved mail connection in the settings page.'
