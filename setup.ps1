$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12 or newer and retry.' }
}
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& '.\.venv\Scripts\python.exe' scripts/local_setup.py
if ($LASTEXITCODE -ne 0) { throw 'Local initialization failed.' }
# Restrict private runtime storage to the current Windows account and SYSTEM.
$taskIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
& icacls.exe (Join-Path $PSScriptRoot 'var') /inheritance:r /grant:r "${taskIdentity}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not protect runtime storage permissions.' }
& '.\.venv\Scripts\python.exe' manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) { throw 'Database setup failed.' }
Write-Host 'Create your sign-in account below. Choose a password of at least 12 characters.'
& '.\.venv\Scripts\python.exe' manage.py createsuperuser
Write-Host 'Next: run .\start.ps1 and open http://127.0.0.1:8000'
