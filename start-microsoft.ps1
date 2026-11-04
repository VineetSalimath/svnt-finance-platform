param([string]$ProfilePath = (Join-Path $PSScriptRoot 'var\entra.local.json'), [switch]$RefreshSecret)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run setup.ps1 first.' }
if (-not (Test-Path -LiteralPath $ProfilePath)) { throw 'Create var\entra.local.json using docs\MICROSOFT_SIGN_IN.md.' }
$taskProfile = Get-Content -LiteralPath $ProfilePath -Raw | ConvertFrom-Json
foreach ($taskField in @('tenant_id', 'client_id', 'user_object_id', 'local_username')) {
    if (-not $taskProfile.$taskField) { throw "Missing profile field: $taskField" }
}
# Only these process variables are changed. The remembered credential is DPAPI ciphertext under private runtime storage.
. (Join-Path $PSScriptRoot 'scripts\entra-secret.ps1')
$taskNames = @('SVNT_ENV','SVNT_ALLOWED_HOSTS','SVNT_ENTRA_ENABLED','SVNT_LOCAL_LOGIN_ENABLED',
    'SVNT_ENTRA_TENANT_ID','SVNT_ENTRA_CLIENT_ID','SVNT_ENTRA_CLIENT_SECRET','SVNT_ENTRA_REDIRECT_URI',
    'SVNT_PENDING_MAIL_TENANT_ID','SVNT_PENDING_MAIL_CLIENT_ID','SVNT_PENDING_MAIL_CLIENT_SECRET',
    'SVNT_PENDING_MAIL_SENDER','SVNT_PENDING_MAIL_INTERNAL_DOMAINS','SVNT_PENDING_MAIL_BASE_URL',
    'SVNT_PENDING_MAIL_ENABLED','SVNT_PENDING_MAIL_MODE')
foreach ($taskMailField in @('TENANT_ID','CLIENT_ID','CLIENT_SECRET','SENDER','INTERNAL_DOMAINS','BASE_URL','ENABLED','MODE')) {
    $taskNames += 'SVNT_RECEIVABLES_MAIL_' + $taskMailField
}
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
    & '.\.venv\Scripts\python.exe' scripts/local_setup.py
    if ($LASTEXITCODE -ne 0) { throw 'Local storage setup failed.' }
    $taskDataPath = if ($env:SVNT_DATA_DIR) { $env:SVNT_DATA_DIR } else { Join-Path $PSScriptRoot 'var' }
    if (-not $env:SVNT_PENDING_MAIL_CLIENT_SECRET -and (Test-Path -LiteralPath (Join-Path $taskDataPath 'credentials\pending-mail-secret.dpapi.json'))) {
        . (Join-Path $PSScriptRoot 'scripts\pending-mail-environment.ps1')
        try { Set-SvntPendingMailEnvironment -DataPath $taskDataPath }
        catch { Write-Warning 'Saved mail credential unavailable. Finance can still start; run setup-pending-mail.ps1 to repair mail.' }
    }
    if (-not $env:SVNT_RECEIVABLES_MAIL_CLIENT_SECRET -and (Test-Path -LiteralPath (Join-Path $taskDataPath 'credentials\receivables-mail-secret.dpapi.json'))) {
        . (Join-Path $PSScriptRoot 'scripts\pending-mail-environment.ps1')
        try { Set-SvntModuleMailEnvironment -DataPath $taskDataPath -Module receivables }
        catch { Write-Warning 'Receivables mail credential unavailable. Run setup-receivables-mail.ps1 to repair that connection.' }
    }
    $taskIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    & icacls.exe $taskDataPath /inheritance:r /grant:r "${taskIdentity}:(OI)(CI)F" 'SYSTEM:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect runtime storage permissions.' }
    $taskSecretPath = Get-SvntEntraSecretPath -DataPath $taskDataPath -TenantId $taskProfile.tenant_id -ClientId $taskProfile.client_id
    if (-not $RefreshSecret -and (Test-Path -LiteralPath $taskSecretPath)) {
        $taskSecret = Read-SvntEntraSecret -Path $taskSecretPath -TenantId $taskProfile.tenant_id -ClientId $taskProfile.client_id
        Write-Host 'Using the saved Entra credential protected by this Windows account.'
    }
    else {
        $taskSecret = Read-Host 'Entra client secret VALUE (hidden; saved encrypted for future starts)' -AsSecureString
        try { Save-SvntEntraSecret -Path $taskSecretPath -TenantId $taskProfile.tenant_id -ClientId $taskProfile.client_id -Secret $taskSecret }
        catch { $taskSecret.Dispose(); throw }
        Write-Host 'Entra credential saved encrypted in private runtime storage.'
    }
    $taskSecretPtr = [IntPtr]::Zero
    try {
        $taskSecretPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($taskSecret)
        $env:SVNT_ENTRA_CLIENT_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($taskSecretPtr)
    }
    finally {
        if ($taskSecretPtr -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskSecretPtr) }
        $taskSecret.Dispose()
    }
    if (-not $env:SVNT_ENTRA_CLIENT_SECRET) { throw 'A client secret value is required.' }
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
