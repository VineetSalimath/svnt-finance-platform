$ErrorActionPreference = 'Stop'
$replyRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$replyData = Join-Path $replyRoot 'var'
if ((Test-Path -LiteralPath (Join-Path $replyData 'mail-paused')) -or -not (Test-Path -LiteralPath (Join-Path $replyData 'pending-reply-sync-enabled'))) {
    Write-Host 'Reply sync paused or disabled. No mailbox read and no mail sent.'
    exit 0
}
Set-Location -LiteralPath $replyRoot
$env:SVNT_DATA_DIR = $replyData
$env:SVNT_ENV = 'local'
$env:SVNT_ENTRA_ENABLED = '0'
Remove-Item Env:SVNT_DB_ENGINE -ErrorAction SilentlyContinue
Remove-Item Env:SVNT_SECRET_KEY -ErrorAction SilentlyContinue
try {
    . (Join-Path $PSScriptRoot 'pending-mail-environment.ps1')
    Set-SvntPendingMailEnvironment -DataPath $replyData
    & (Join-Path $replyRoot '.venv\Scripts\python.exe') manage.py sync_pending_billing_replies
    if ($LASTEXITCODE -ne 0) { throw 'Reply sync failed; no cursor is advanced past a failed page. Check mailbox read permission.' }
}
finally { Remove-Item Env:SVNT_PENDING_MAIL_CLIENT_SECRET -ErrorAction SilentlyContinue }
