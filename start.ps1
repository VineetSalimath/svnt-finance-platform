$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run .\setup.ps1 first.' }
& '.\.venv\Scripts\python.exe' scripts/local_setup.py
if ($LASTEXITCODE -ne 0) { throw 'Local initialization failed.' }
$taskIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskDataPath = if ($env:SVNT_DATA_DIR) { $env:SVNT_DATA_DIR } else { Join-Path $PSScriptRoot 'var' }
& icacls.exe $taskDataPath /inheritance:r /grant:r "${taskIdentity}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not protect runtime storage permissions.' }
& '.\.venv\Scripts\python.exe' manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Database setup failed.' }
& '.\.venv\Scripts\python.exe' manage.py cleanup_runs
if ($LASTEXITCODE -ne 0) { throw 'Startup cleanup failed.' }
Write-Host 'SVNT Finance is available at http://127.0.0.1:8000'
Write-Host 'Keep this window open. Press Ctrl+C to stop.'
& '.\.venv\Scripts\waitress-serve.exe' --listen=127.0.0.1:8000 --threads=4 --max-request-body-size=23068672 svnt.wsgi:application
