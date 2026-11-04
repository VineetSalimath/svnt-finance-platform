param([switch]$Preview)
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
    if ($Preview) {
        & (Join-Path $mailRoot '.venv\Scripts\python.exe') manage.py pending_billing_reminders --preview
    }
    else {
        . (Join-Path $PSScriptRoot 'pending-mail-environment.ps1')
        Set-SvntPendingMailEnvironment -DataPath $env:SVNT_DATA_DIR
        $mailLog = Join-Path $env:SVNT_DATA_DIR 'pending-mail-job.log'
        ('Job started: ' + (Get-Date -Format o)) | Out-File -LiteralPath $mailLog -Append -Encoding utf8
        & (Join-Path $mailRoot '.venv\Scripts\python.exe') manage.py pending_billing_reminders --deliver |
            Tee-Object -FilePath $mailLog -Append
    }
    if ($LASTEXITCODE -ne 0) { throw 'Pending billing job failed. Check the task history and local log.' }
}
finally { Remove-Item Env:SVNT_PENDING_MAIL_CLIENT_SECRET -ErrorAction SilentlyContinue }
