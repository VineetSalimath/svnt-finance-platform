param(
    [ValidateRange(1024,65535)][int]$Port = 8017,
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pendingPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pendingPython)) {
    $pendingPython = Join-Path (Split-Path -Parent $PSScriptRoot) 'svnt-finance-platform\.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $pendingPython)) {
    throw 'Python dependencies are missing. Run setup.ps1 in this checkout first.'
}

# The local acceptance environment has its own data and existing test account.
$env:SVNT_DATA_DIR = Join-Path $PSScriptRoot 'var\development'
$env:SVNT_ENV = 'local'
$env:SVNT_DEBUG = '0'
$env:SVNT_ALLOWED_HOSTS = '127.0.0.1,localhost'
$env:SVNT_ENTRA_ENABLED = '0'
$env:SVNT_LOCAL_LOGIN_ENABLED = '1'
$env:SVNT_TRACKER_EMAIL_ENABLED = '0'
Remove-Item Env:SVNT_SECRET_KEY -ErrorAction SilentlyContinue
Remove-Item Env:SVNT_DB_ENGINE -ErrorAction SilentlyContinue
& $pendingPython scripts/local_setup.py
if ($LASTEXITCODE -ne 0) { throw 'Local initialization failed.' }
& $pendingPython manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Test database migration failed.' }
& $pendingPython manage.py check
if ($LASTEXITCODE -ne 0) { throw 'Application checks failed.' }
if ($CheckOnly) { exit 0 }

$pendingExistingListener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($pendingExistingListener) {
    throw "Port $Port already has a running server. Stop the previous Pending Billing test window before starting another, or choose -Port with a different unused port."
}

$Host.UI.RawUI.WindowTitle = 'SVNT Pending Billing - Local Test'
Write-Host ''
Write-Host "Open http://127.0.0.1:$Port/pending-billing/" -ForegroundColor Green
Write-Host 'Sign in with your pending-qa test account.'
Write-Host "Test data: $env:SVNT_DATA_DIR"
Write-Host 'Keep this window open while testing. Press Ctrl+C to stop.'
Write-Host ''
& $pendingPython -m waitress "--listen=127.0.0.1:$Port" --threads=4 --max-request-body-size=23068672 svnt.wsgi:application
if ($LASTEXITCODE -ne 0) { throw 'The local server stopped with an error. Review the message above.' }
