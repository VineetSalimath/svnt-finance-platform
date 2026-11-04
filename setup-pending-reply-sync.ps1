$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$replyRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$replyUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$replyAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "' + (Join-Path $replyRoot 'scripts\run-pending-replies.ps1') + '"') -WorkingDirectory $replyRoot
$replyTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)
$replyPrincipal = New-ScheduledTaskPrincipal -UserId $replyUser -LogonType Interactive -RunLevel Limited
$replySettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
$replySettings.Enabled = $false
Register-ScheduledTask -TaskName 'SVNT Finance Billing Reply Sync' -Action $replyAction -Trigger $replyTrigger -Principal $replyPrincipal -Settings $replySettings -Force | Out-Null
Disable-ScheduledTask -TaskName 'SVNT Finance Billing Reply Sync' | Out-Null
Write-Host 'Billing reply sync task installed DISABLED. No mailbox read, email sent, or pause marker changed. Activation requires a later explicit decision.'
