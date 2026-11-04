$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
. (Join-Path $PSScriptRoot '..\scripts\pending-mail-environment.ps1')
$mailTestRoot = Join-Path ([IO.Path]::GetTempPath()) ('svnt-mail-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $mailTestRoot | Out-Null
$mailNames = @('SVNT_PENDING_MAIL_CLIENT_SECRET','SVNT_PENDING_MAIL_TENANT_ID','SVNT_PENDING_MAIL_CLIENT_ID',
    'SVNT_PENDING_MAIL_SENDER','SVNT_PENDING_MAIL_INTERNAL_DOMAINS','SVNT_PENDING_MAIL_BASE_URL',
    'SVNT_PENDING_MAIL_ENABLED','SVNT_PENDING_MAIL_MODE')
$mailNames += @($mailNames | ForEach-Object { $_.Replace('SVNT_PENDING_MAIL_', 'SVNT_RECEIVABLES_MAIL_') })
$mailPrevious = @{}
foreach ($mailName in $mailNames) { $mailPrevious[$mailName] = [Environment]::GetEnvironmentVariable($mailName, 'Process') }
$mailTenant = '11111111-1111-1111-1111-111111111111'
$mailClient = '22222222-2222-2222-2222-222222222222'
$mailSynthetic = 'synthetic-only-' + [Guid]::NewGuid().ToString('N')
$mailSecure = ConvertTo-SecureString $mailSynthetic -AsPlainText -Force
try {
    @{tenant_id=$mailTenant;client_id=$mailClient;sender='finance@example.com';internal_domains='example.com';base_url=''} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $mailTestRoot 'pending-mail.local.json') -Encoding UTF8
    $mailPath = Join-Path $mailTestRoot 'credentials\pending-mail-secret.dpapi.json'
    Save-SvntEntraSecret -Path $mailPath -TenantId $mailTenant -ClientId $mailClient -Secret $mailSecure
    if ((Get-Content -LiteralPath $mailPath -Raw).Contains($mailSynthetic)) { throw 'Plaintext credential stored.' }
    Set-SvntPendingMailEnvironment -DataPath $mailTestRoot
    if ($env:SVNT_PENDING_MAIL_CLIENT_SECRET -ne $mailSynthetic -or $env:SVNT_PENDING_MAIL_MODE -ne 'live' -or
        $env:SVNT_PENDING_MAIL_ENABLED -ne '1' -or $env:SVNT_PENDING_MAIL_SENDER -ne 'finance@example.com') { throw 'Mail environment load failed.' }
    @{tenant_id=$mailTenant;client_id=$mailClient;sender='receivables@example.com';internal_domains='example.com';base_url=''} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $mailTestRoot 'receivables-mail.local.json') -Encoding UTF8
    $receivableSecure = ConvertTo-SecureString 'synthetic-receivables-only' -AsPlainText -Force
    try { Save-SvntEntraSecret -Path (Join-Path $mailTestRoot 'credentials\receivables-mail-secret.dpapi.json') -TenantId $mailTenant -ClientId $mailClient -Secret $receivableSecure }
    finally { $receivableSecure.Dispose() }
    Set-SvntModuleMailEnvironment -DataPath $mailTestRoot -Module receivables
    if ($env:SVNT_RECEIVABLES_MAIL_CLIENT_SECRET -ne 'synthetic-receivables-only' -or $env:SVNT_RECEIVABLES_MAIL_SENDER -ne 'receivables@example.com' -or
        $env:SVNT_PENDING_MAIL_CLIENT_SECRET -ne $mailSynthetic -or $env:SVNT_PENDING_MAIL_SENDER -ne 'finance@example.com') { throw 'Module credentials were mixed.' }
    @{tenant_id=$mailTenant;client_id='33333333-3333-3333-3333-333333333333';sender='finance@example.com'} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $mailTestRoot 'pending-mail.local.json') -Encoding UTF8
    $mailRejected = $false
    try { Set-SvntPendingMailEnvironment -DataPath $mailTestRoot }
    catch { $mailRejected = $_.Exception.Message.Contains('setup-pending-mail.ps1') -and -not $_.Exception.Message.Contains($mailSynthetic) }
    if (-not $mailRejected) { throw 'Credential mismatch did not fail safely.' }
    Write-Output 'PASS: encrypted mail credentials isolated by module and app, live environment initialized, no plaintext storage, safe mismatch error.'
}
finally {
    $mailSecure.Dispose()
    foreach ($mailName in $mailNames) { [Environment]::SetEnvironmentVariable($mailName, $mailPrevious[$mailName], 'Process') }
    $mailResolved = [IO.Path]::GetFullPath($mailTestRoot)
    $mailParent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\')
    if ([IO.Path]::GetDirectoryName($mailResolved).TrimEnd('\') -eq $mailParent -and [IO.Path]::GetFileName($mailResolved).StartsWith('svnt-mail-test-')) {
        Remove-Item -LiteralPath $mailResolved -Recurse -Force
    }
}
