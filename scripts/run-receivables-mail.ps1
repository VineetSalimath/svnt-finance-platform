param([switch]$Deliver, [switch]$PrepareDrafts)
$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$mailRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
Set-Location -LiteralPath $mailRoot
$env:SVNT_DATA_DIR = Join-Path $mailRoot 'var'
$env:SVNT_ENV = 'local'
$env:SVNT_ENTRA_ENABLED = '0'
Remove-Item Env:SVNT_DB_ENGINE -ErrorAction SilentlyContinue
Remove-Item Env:SVNT_SECRET_KEY -ErrorAction SilentlyContinue
try {
    . (Join-Path $PSScriptRoot 'pending-mail-environment.ps1')
    Set-SvntModuleMailEnvironment -DataPath $env:SVNT_DATA_DIR -Module receivables
    $mailOptions = if ($Deliver) { @('--deliver') } else { @() }
    if ($PrepareDrafts) { $mailOptions += '--prepare-drafts' }
    & (Join-Path $mailRoot '.venv\Scripts\python.exe') manage.py tracker_reminders @mailOptions
    if ($LASTEXITCODE -ne 0) { throw 'Receivables reminder job failed.' }
}
finally { Remove-Item Env:SVNT_RECEIVABLES_MAIL_CLIENT_SECRET -ErrorAction SilentlyContinue }
