$ErrorActionPreference = 'Stop'
$env:PSModulePath = @(
    (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'WindowsPowerShell\Modules'),
    (Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
    (Join-Path $PSHOME 'Modules')
) -join ';'
$draftRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$draftProfile = Get-Content -LiteralPath (Join-Path $draftRoot 'var\receivables-mail.local.json') -Raw | ConvertFrom-Json
if ($draftProfile.sender -ne 'rehman@svntech.com') { throw 'Verify the receivables sender is rehman@svntech.com first.' }
$null = [Guid]::Parse($draftProfile.client_id)
Import-Module ExchangeOnlineManagement
Connect-ExchangeOnline
$draftMailbox = Get-EXOMailbox -Identity 'rehman@svntech.com'
if ($draftMailbox.PrimarySmtpAddress.ToString() -ne 'rehman@svntech.com') { throw 'Unexpected mailbox primary address.' }
$draftPrincipals = @(Get-ServicePrincipal | Where-Object { $_.AppId.ToString() -eq $draftProfile.client_id })
if ($draftPrincipals.Count -ne 1) { throw 'Cannot uniquely find the configured reminder app in Exchange. Verify the Enterprise Application Object ID.' }
$draftScopeName = 'SVNT Receivables Draft Mailbox'
$draftScope = Get-ManagementScope -Identity $draftScopeName -ErrorAction SilentlyContinue
if (-not $draftScope) { $draftScope = New-ManagementScope -Name $draftScopeName -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'rehman@svntech.com'" }
$draftRecipients = @(Get-Recipient -RecipientPreviewFilter $draftScope.RecipientFilter)
if ($draftRecipients.Count -ne 1 -or $draftRecipients[0].PrimarySmtpAddress.ToString() -ne 'rehman@svntech.com') { throw 'Draft permission scope must contain Rehman only. No existing scope was changed.' }
$draftAssignmentName = 'SVNT Receivables Draft ReadWrite'
if (-not (Get-ManagementRoleAssignment -Identity $draftAssignmentName -ErrorAction SilentlyContinue)) {
    New-ManagementRoleAssignment -Name $draftAssignmentName -Role 'Application Mail.ReadWrite' -App $draftPrincipals[0].Identity -CustomResourceScope $draftScopeName | Out-Null
}
$draftAuthorization = @(Test-ServicePrincipalAuthorization -Identity $draftPrincipals[0].Identity -Resource 'rehman@svntech.com')
$draftAuthorization | Format-Table RoleName,AllowedResourceScope,InScope
if (-not ($draftAuthorization | Where-Object { $_.RoleName -eq 'Application Mail.ReadWrite' -and $_.InScope -eq $true -and $_.AllowedResourceScope -eq $draftScopeName })) { throw 'Mailbox-scoped draft authorization was not verified.' }
Write-Host 'Rehman mailbox Mail.ReadWrite verified. No drafts created, emails sent, schedules enabled or pause files changed.'
Write-Host 'Do not add tenant-wide Mail.ReadWrite in Entra. Existing Entra grants are additive and must be reviewed separately.'
