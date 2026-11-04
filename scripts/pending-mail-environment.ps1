# Dot-source only. No credentials are read until the function is called.
. (Join-Path $PSScriptRoot 'entra-secret.ps1')
function Set-SvntPendingMailEnvironment {
    param([Parameter(Mandatory)][string]$DataPath)
    $mailProfile = Get-Content -LiteralPath (Join-Path $DataPath 'pending-mail.local.json') -Raw | ConvertFrom-Json
    $null = [Guid]::Parse($mailProfile.tenant_id)
    $null = [Guid]::Parse($mailProfile.client_id)
    $mailPath = Join-Path $DataPath 'credentials\pending-mail-secret.dpapi.json'
    try { $mailSecure = Read-SvntEntraSecret -Path $mailPath -TenantId $mailProfile.tenant_id -ClientId $mailProfile.client_id }
    catch { throw 'Mail credential unavailable for this Windows account. Run setup-pending-mail.ps1 to save it again.' }
    $mailPointer = [IntPtr]::Zero
    try {
        $mailPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($mailSecure)
        $env:SVNT_PENDING_MAIL_CLIENT_SECRET = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($mailPointer)
        $env:SVNT_PENDING_MAIL_TENANT_ID = $mailProfile.tenant_id
        $env:SVNT_PENDING_MAIL_CLIENT_ID = $mailProfile.client_id
        $env:SVNT_PENDING_MAIL_SENDER = $mailProfile.sender
        $env:SVNT_PENDING_MAIL_INTERNAL_DOMAINS = $mailProfile.internal_domains
        $env:SVNT_PENDING_MAIL_BASE_URL = $mailProfile.base_url
        $env:SVNT_PENDING_MAIL_ENABLED = '1'
        $env:SVNT_PENDING_MAIL_MODE = 'live'
    }
    finally {
        if ($mailPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($mailPointer) }
        $mailSecure.Dispose()
    }
}
