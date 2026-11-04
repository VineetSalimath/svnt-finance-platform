$ErrorActionPreference = 'Stop'
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$mailData = Join-Path $PSScriptRoot 'var'
$mailProfile = Get-Content -LiteralPath (Join-Path $mailData 'receivables-mail.local.json') -Raw | ConvertFrom-Json
$null = [Guid]::Parse($mailProfile.tenant_id)
$null = [Guid]::Parse($mailProfile.client_id)
if (-not $mailProfile.sender) { throw 'Configure the approved receivables sender first.' }
. (Join-Path $PSScriptRoot 'scripts\entra-secret.ps1')
Write-Host ('Receivables and retention sender: ' + $mailProfile.sender)
$mailSecure = Read-Host 'Mail app client secret VALUE (hidden; saved encrypted for this Windows user)' -AsSecureString
try {
    Save-SvntEntraSecret -Path (Join-Path $mailData 'credentials\receivables-mail-secret.dpapi.json') -TenantId $mailProfile.tenant_id -ClientId $mailProfile.client_id -Secret $mailSecure
}
finally { $mailSecure.Dispose() }
Write-Host 'Receivables mail credential saved. No emails sent; existing reminder rules and schedules unchanged.'
Write-Host 'Restart Finance with start-microsoft.ps1 to load the connection. The receivables job uses scripts\run-receivables-mail.ps1 -Deliver.'
