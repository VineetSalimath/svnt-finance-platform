$ErrorActionPreference = 'Stop'
$env:PSModulePath = @(
    (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'WindowsPowerShell\Modules'),
    (Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
    (Join-Path $PSHOME 'Modules')
) -join ';'
$billingReadRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$billingReadProfile = Get-Content -LiteralPath (Join-Path $billingReadRoot 'var\pending-mail.local.json') -Raw | ConvertFrom-Json
if ($billingReadProfile.sender -ne 'billing@svntech.com') { throw 'Verify the pending billing sender is billing@svntech.com first.' }
$null = [Guid]::Parse($billingReadProfile.client_id)
Import-Module ExchangeOnlineManagement
Connect-ExchangeOnline
$billingReadMailbox = Get-EXOMailbox -Identity 'billing@svntech.com'
if ($billingReadMailbox.PrimarySmtpAddress.ToString() -ne 'billing@svntech.com') { throw 'Unexpected mailbox primary address.' }
$billingReadPrincipals = @(Get-ServicePrincipal | Where-Object { $_.AppId.ToString() -eq $billingReadProfile.client_id })
if ($billingReadPrincipals.Count -ne 1) { throw 'Cannot uniquely find the configured reminder app in Exchange. Verify the Enterprise Application Object ID.' }
$billingReadScopeName = 'SVNT Finance Billing Mailbox'
$billingReadScope = Get-ManagementScope -Identity $billingReadScopeName -ErrorAction SilentlyContinue
# Reuse the existing billing-only sending scope. Never widen it.
if (-not $billingReadScope) { $billingReadScope = New-ManagementScope -Name $billingReadScopeName -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'billing@svntech.com'" }
$billingReadScopeName = $billingReadScope.Name
$billingReadFilter = ($billingReadScope.RecipientFilter.ToString() -replace '[\s()]', '').ToLowerInvariant()
if ($billingReadFilter -ne "primarysmtpaddress-eq'billing@svntech.com'") { throw 'Existing scope is not restricted explicitly to Billing. No permission was granted or scope changed.' }
$billingReadRecipients = @(Get-Recipient -RecipientPreviewFilter $billingReadScope.RecipientFilter -ResultSize Unlimited)
if ($billingReadRecipients.Count -ne 1 -or $billingReadRecipients[0].PrimarySmtpAddress.ToString() -ne 'billing@svntech.com') { throw 'Billing reply permission scope must contain Billing only. No existing scope was changed.' }
Write-Host ('Using verified Billing mailbox scope: ' + $billingReadScopeName)
$billingReadAssignmentName = 'SVNT Billing Reply Read'
if (-not (Get-ManagementRoleAssignment -Identity $billingReadAssignmentName -ErrorAction SilentlyContinue)) {
    New-ManagementRoleAssignment -Name $billingReadAssignmentName -Role 'Application Mail.Read' -App $billingReadPrincipals[0].Identity -CustomResourceScope $billingReadScopeName | Out-Null
}
$billingReadAuthorization = @(Test-ServicePrincipalAuthorization -Identity $billingReadPrincipals[0].Identity -Resource 'billing@svntech.com')
$billingReadAuthorization | Format-Table RoleName,AllowedResourceScope,InScope
if (-not ($billingReadAuthorization | Where-Object { $_.RoleName -eq 'Application Mail.Read' -and $_.InScope -eq $true -and $_.AllowedResourceScope -eq $billingReadScopeName })) { throw 'Mailbox-scoped reply read authorization was not verified.' }
Write-Host 'Billing mailbox Mail.Read verified. No drafts created, emails sent, schedules enabled or pause files changed.'
Write-Host 'Do not add tenant-wide Mail.Read in Entra. Existing Entra grants are additive and must be reviewed separately.'
