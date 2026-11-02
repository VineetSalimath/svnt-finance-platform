# Local Windows credential storage. Dot-source this file; it performs no work on import.
function Get-SvntEntraSecretPath {
    param([Parameter(Mandatory)][string]$DataPath,
          [Parameter(Mandatory)][string]$TenantId,
          [Parameter(Mandatory)][string]$ClientId)
    $taskHash = [System.Security.Cryptography.SHA256]::Create()
    try {
        $taskKey = ($TenantId.Trim().ToLowerInvariant() + ':' + $ClientId.Trim().ToLowerInvariant())
        $taskDigest = $taskHash.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($taskKey))
        $taskName = ([BitConverter]::ToString($taskDigest)).Replace('-', '').ToLowerInvariant()
        return (Join-Path (Join-Path $DataPath 'credentials') ('entra-' + $taskName + '.dpapi.json'))
    }
    finally { $taskHash.Dispose() }
}

function Save-SvntEntraSecret {
    param([Parameter(Mandatory)][string]$Path,
          [Parameter(Mandatory)][string]$TenantId,
          [Parameter(Mandatory)][string]$ClientId,
          [Parameter(Mandatory)][System.Security.SecureString]$Secret)
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw 'Local secret storage requires Windows DPAPI.' }
    if ($Secret.Length -eq 0) { throw 'An empty secret cannot be saved.' }
    $taskDirectory = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($Path))
    if (-not (Test-Path -LiteralPath $taskDirectory)) { New-Item -ItemType Directory -Path $taskDirectory -Force | Out-Null }
    if ((Get-Item -LiteralPath $taskDirectory).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Credential directory must not be a link.' }
    if ((Test-Path -LiteralPath $Path) -and ((Get-Item -LiteralPath $Path).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Credential file must not be a link.' }
    $taskUserSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $taskDirectory /inheritance:r /grant:r "*${taskUserSid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect the credential directory.' }
    $taskAcl = Get-Acl -LiteralPath $taskDirectory
    $taskOtherSids = $taskAcl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]) |
        Where-Object { $_.IdentityReference.Value -notin @($taskUserSid, 'S-1-5-18') } |
        ForEach-Object { $_.IdentityReference.Value } | Select-Object -Unique
    foreach ($taskOtherSid in $taskOtherSids) {
        & icacls.exe $taskDirectory /remove ('*' + $taskOtherSid) | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove broad credential directory access.' }
    }
    # No custom encryption key: PowerShell uses the current Windows user's DPAPI context.
    $taskCipher = ConvertFrom-SecureString -SecureString $Secret -ErrorAction Stop
    $taskPayload = @{ version = 1; tenant_id = $TenantId.ToLowerInvariant(); client_id = $ClientId.ToLowerInvariant(); ciphertext = $taskCipher }
    $taskTemporary = Join-Path $taskDirectory ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        $taskPayload | ConvertTo-Json -Compress | Set-Content -LiteralPath $taskTemporary -Encoding UTF8 -NoNewline
        Move-Item -LiteralPath $taskTemporary -Destination $Path -Force
    }
    finally {
        if (Test-Path -LiteralPath $taskTemporary) { Remove-Item -LiteralPath $taskTemporary }
    }
}

function Read-SvntEntraSecret {
    param([Parameter(Mandatory)][string]$Path,
          [Parameter(Mandatory)][string]$TenantId,
          [Parameter(Mandatory)][string]$ClientId)
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw 'Local secret storage requires Windows DPAPI.' }
    try {
        $taskPayload = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
        if ($taskPayload.version -ne 1 -or $taskPayload.tenant_id -ne $TenantId -or $taskPayload.client_id -ne $ClientId) {
            throw 'Credential profile does not match.'
        }
        $taskSecure = ConvertTo-SecureString -String $taskPayload.ciphertext -ErrorAction Stop
        if ($taskSecure.Length -eq 0) { $taskSecure.Dispose(); throw 'Stored credential is empty.' }
        return $taskSecure
    }
    catch { throw 'The saved Entra secret cannot be read by this Windows account or does not match this app. Run start-microsoft.ps1 -RefreshSecret to replace it.' }
}
