$ErrorActionPreference = 'Stop'
$sourcePath = Join-Path $PSScriptRoot '..\scripts\authorize-receivables-drafts.ps1'
$sourceText = Get-Content -LiteralPath $sourcePath -Raw
$scopeStart = $sourceText.IndexOf('$draftScopeName =')
$scopeEnd = $sourceText.IndexOf('$draftAssignmentName =')
if ($scopeStart -lt 0 -or $scopeEnd -le $scopeStart) { throw 'Scope validation block not found.' }
$scopeBlock = [scriptblock]::Create($sourceText.Substring($scopeStart, $scopeEnd - $scopeStart))
function Get-ManagementScope { param($Identity,$ErrorAction) if ($Identity -eq $script:existingName) { [pscustomobject]@{Name=$Identity;RecipientFilter=$script:filter} } }
function New-ManagementScope { param($Name,$RecipientRestrictionFilter) $script:created++; [pscustomobject]@{Name=$Name;RecipientFilter=$RecipientRestrictionFilter} }
function Get-Recipient { param($RecipientPreviewFilter,$ResultSize) foreach($address in $script:addresses) { [pscustomobject]@{PrimarySmtpAddress=$address} } }
foreach ($name in @('SVNT Finance Reminder Mailbox','SVNT Receivables Draft Mailbox','')) {
    $script:existingName=$name; $script:filter="(PrimarySmtpAddress -eq 'rehman@Svntech.com')"
    $script:addresses=@('rehman@svntech.com'); $script:created=0
    . $scopeBlock
    $expectedName=if($name){$name}else{'SVNT Receivables Draft Mailbox'}
    $expectedCreates=if($name){0}else{1}
    if($draftScopeName -ne $expectedName -or $script:created -ne $expectedCreates){throw 'Existing scope was not reused correctly.'}
}
$script:existingName='SVNT Finance Reminder Mailbox';$script:filter="PrimarySmtpAddress -like '*@svntech.com'"
$rejected=$false;try { . $scopeBlock } catch { $rejected=$true }
if(-not $rejected){throw 'Broad scope was not rejected.'}
$script:filter="PrimarySmtpAddress -eq 'rehman@svntech.com'";$script:addresses=@('billing@svntech.com')
$rejected=$false;try { . $scopeBlock } catch { $rejected=$true }
if(-not $rejected){throw 'Wrong mailbox was not rejected.'}
Write-Host 'Passed 5 mocked Exchange scope cases. No Microsoft connection or permission changes.'
