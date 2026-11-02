$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\entra-secret.ps1')
$taskTestRoot = Join-Path ([IO.Path]::GetTempPath()) ('svnt-secret-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $taskTestRoot | Out-Null
$taskTenant = '11111111-1111-1111-1111-111111111111'
$taskClient = '22222222-2222-2222-2222-222222222222'
$taskOriginal = 'synthetic-only-' + [Guid]::NewGuid().ToString('N')
$taskSecure = ConvertTo-SecureString -String $taskOriginal -AsPlainText -Force
$taskReplacement = ConvertTo-SecureString -String ('replacement-' + [Guid]::NewGuid().ToString('N')) -AsPlainText -Force
function Assert-SecretTest([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
try {
    $taskPath = Get-SvntEntraSecretPath -DataPath $taskTestRoot -TenantId $taskTenant -ClientId $taskClient
    $taskOtherPath = Get-SvntEntraSecretPath -DataPath $taskTestRoot -TenantId $taskTenant -ClientId '33333333-3333-3333-3333-333333333333'
    Assert-SecretTest ($taskPath -ne $taskOtherPath) 'Credentials must be scoped to the application.'
    Save-SvntEntraSecret -Path $taskPath -TenantId $taskTenant -ClientId $taskClient -Secret $taskSecure
    $taskStored = Get-Content -LiteralPath $taskPath -Raw
    Assert-SecretTest (-not $taskStored.Contains($taskOriginal)) 'Plaintext must not be stored.'
    $taskRestored = Read-SvntEntraSecret -Path $taskPath -TenantId $taskTenant -ClientId $taskClient
    $taskPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($taskRestored)
    try { Assert-SecretTest ([Runtime.InteropServices.Marshal]::PtrToStringBSTR($taskPointer) -eq $taskOriginal) 'Encrypted roundtrip failed.' }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($taskPointer); $taskRestored.Dispose() }
    $taskRejected = $false
    try { $taskUnexpected = Read-SvntEntraSecret -Path $taskPath -TenantId 'different-tenant' -ClientId $taskClient }
    catch { $taskRejected = $_.Exception.Message.Contains('-RefreshSecret') }
    Assert-SecretTest $taskRejected 'A mismatched app/tenant must be rejected.'
    Save-SvntEntraSecret -Path $taskPath -TenantId $taskTenant -ClientId $taskClient -Secret $taskReplacement
    $taskRestored = Read-SvntEntraSecret -Path $taskPath -TenantId $taskTenant -ClientId $taskClient
    Assert-SecretTest ($taskRestored.Length -eq $taskReplacement.Length) 'Credential replacement failed.'
    $taskRestored.Dispose()
    $taskAcl = Get-Acl -LiteralPath ([IO.Path]::GetDirectoryName($taskPath))
    Assert-SecretTest $taskAcl.AreAccessRulesProtected 'Credential directory must not inherit broad permissions.'
    $taskAllowed = @([System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18')
    foreach ($taskRule in $taskAcl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier])) {
        Assert-SecretTest ($taskRule.IdentityReference.Value -in $taskAllowed) 'Unexpected credential directory access.'
    }
    Set-Content -LiteralPath $taskPath -Value '{"version":1,"ciphertext":"broken"}'
    $taskRejected = $false
    try { $taskUnexpected = Read-SvntEntraSecret -Path $taskPath -TenantId $taskTenant -ClientId $taskClient }
    catch { $taskRejected = $_.Exception.Message.Contains('-RefreshSecret') -and -not $_.Exception.Message.Contains($taskOriginal) }
    Assert-SecretTest $taskRejected 'Corrupt credentials must fail with safe replacement instructions.'
    Write-Output 'PASS: DPAPI roundtrip, app scoping, replacement, restricted ACLs, corruption handling, and no plaintext storage.'
}
finally {
    $taskSecure.Dispose(); $taskReplacement.Dispose()
    $taskResolved = [IO.Path]::GetFullPath($taskTestRoot)
    $taskTempParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
    if ([IO.Path]::GetDirectoryName($taskResolved).TrimEnd('\') -eq $taskTempParent -and [IO.Path]::GetFileName($taskResolved).StartsWith('svnt-secret-test-')) {
        Remove-Item -LiteralPath $taskResolved -Recurse -Force
    }
}
