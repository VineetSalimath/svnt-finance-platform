# Dot-source only. No credentials are read until the function is called.
. (Join-Path $PSScriptRoot 'entra-secret.ps1')
function Set-SvntModuleMailEnvironment {
    param([Parameter(Mandatory)][string]$DataPath,
          [Parameter(Mandatory)][ValidateSet('pending','receivables')][string]$Module)
    $mailPrefix = if ($Module -eq 'pending') { 'SVNT_PENDING_MAIL_' } else { 'SVNT_RECEIVABLES_MAIL_' }
    $mailProfile = Get-Content -LiteralPath (Join-Path $DataPath ($Module + '-mail.local.json')) -Raw | ConvertFrom-Json
    $null = [Guid]::Parse($mailProfile.tenant_id)
    $null = [Guid]::Parse($mailProfile.client_id)
    $mailPath = Join-Path $DataPath ('credentials\' + $Module + '-mail-secret.dpapi.json')
    try { $mailSecure = Read-SvntEntraSecret -Path $mailPath -TenantId $mailProfile.tenant_id -ClientId $mailProfile.client_id }
    catch { throw ('Mail credential unavailable for this Windows account. Run setup-' + $Module + '-mail.ps1 to save it again.') }
    $mailPointer = [IntPtr]::Zero
    try {
        $mailPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($mailSecure)
        [Environment]::SetEnvironmentVariable(($mailPrefix + 'CLIENT_SECRET'), [Runtime.InteropServices.Marshal]::PtrToStringBSTR($mailPointer), 'Process')
        foreach ($mailField in @('tenant_id','client_id','sender','internal_domains','base_url')) {
            [Environment]::SetEnvironmentVariable(($mailPrefix + $mailField.ToUpperInvariant()), $mailProfile.$mailField, 'Process')
        }
        [Environment]::SetEnvironmentVariable(($mailPrefix + 'ENABLED'), '1', 'Process')
        [Environment]::SetEnvironmentVariable(($mailPrefix + 'MODE'), 'live', 'Process')
    }
    finally {
        if ($mailPointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($mailPointer) }
        $mailSecure.Dispose()
    }
}

function Set-SvntPendingMailEnvironment {
    param([Parameter(Mandatory)][string]$DataPath)
    Set-SvntModuleMailEnvironment -DataPath $DataPath -Module pending
}
