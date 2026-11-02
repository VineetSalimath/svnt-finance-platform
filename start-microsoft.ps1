param([string]$ProfilePath = (Join-Path $PSScriptRoot 'var\entra.local.json'))
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run setup.ps1 first.' }
if (-not (Test-Path -LiteralPath $ProfilePath)) { throw 'Create var\entra.local.json using docs\MICROSOFT_SIGN_IN.md.' }
$taskProfile = Get-Content -LiteralPath $ProfilePath -Raw | ConvertFrom-Json
foreach ($taskField in @('tenant_id', 'client_id', 'user_object_id', 'local_username')) {
    if (-not $taskProfile.$taskField) { throw "Missing profile field: $taskField" }
}
# Only these process variables are changed. Nothing is written to a secret file.
$taskNames = @('SVNT_ENV','SVNT_ALLOWED_HOSTS','SVNT_ENTRA_ENABLED','SVNT_LOCAL_LOGIN_ENABLED',
    'SVNT_ENTRA_TENANT_ID','SVNT_ENTRA_CLIENT_ID','SVNT_ENTRA_CLIENT_SECRET','SVNT_ENTRA_REDIRECT_URI')
$taskPrevious = @{}
foreach ($taskName in $taskNames) { $taskPrevious[$taskName] = [Environment]::GetEnvironmentVariable($taskName, 'Process') }
try {
    $env:SVNT_ENV = 'local'
    $env:SVNT_ALLOWED_HOSTS = 'localhost,127.0.0.1'
    $env:SVNT_ENTRA_ENABLED = '1'
    $env:SVNT_LOCAL_LOGIN_ENABLED = '1'
    $env:SVNT_ENTRA_TENANT_ID = $taskProfile.tenant_id
    $env:SVNT_ENTRA_CLIENT_ID = $taskProfile.client_id
    $env:SVNT_ENTRA_REDIRECT_URI = 'http://localhost:8000/auth/microsoft/callback/'
    $taskSecret = Read-Host 'Entra client secret VALUE (hidden; never paste it into chat)' -AsSecureString
    $taskSecretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($taskSecret)
    try { $env:SVNT_ENTRA_CLIENT_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($taskSecretPtr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskSecretPtr); $taskSecret.Dispose() }
    if (-not $env:SVNT_ENTRA_CLIENT_SECRET) { throw 'A client secret value is required.' }
    & '.\.venv\Scripts\python.exe' scripts/local_setup.py
    if ($LASTEXITCODE -ne 0) { throw 'Local storage setup failed.' }
    $taskDataPath = if ($env:SVNT_DATA_DIR) { $env:SVNT_DATA_DIR } else { Join-Path $PSScriptRoot 'var' }
    $taskIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    & icacls.exe $taskDataPath /inheritance:r /grant:r "${taskIdentity}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect runtime storage permissions.' }
    & '.\.venv\Scripts\python.exe' scripts/backup_local_db.py
    if ($LASTEXITCODE -ne 0) { throw 'Backup failed. Database was not migrated.' }
    & '.\.venv\Scripts\python.exe' manage.py migrate --noinput
    if ($LASTEXITCODE -ne 0) { throw 'Database setup failed.' }
    & '.\.venv\Scripts\python.exe' manage.py link_entra_user --user $taskProfile.local_username --tenant-id $taskProfile.tenant_id --object-id $taskProfile.user_object_id
    if ($LASTEXITCODE -ne 0) { throw 'Microsoft account linking failed.' }
    & '.\.venv\Scripts\python.exe' manage.py cleanup_runs
    if ($LASTEXITCODE -ne 0) { throw 'Startup cleanup failed.' }
    Write-Host 'Open http://localhost:8000/login/ and choose Sign in with Microsoft.'
    Write-Host 'Keep this window open. Press Ctrl+C to stop. Local login remains available during testing.'
    & '.\.venv\Scripts\waitress-serve.exe' --listen=127.0.0.1:8000 --threads=4 --max-request-body-size=23068672 svnt.wsgi:application
    if ($LASTEXITCODE -ne 0) { throw 'Server stopped with an error. Check whether another server already uses port 8000.' }
}
finally {
    foreach ($taskName in $taskNames) { [Environment]::SetEnvironmentVariable($taskName, $taskPrevious[$taskName], 'Process') }
}
