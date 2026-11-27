#Requires -Version 7.0
#Requires -PSEdition Core
#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Add a geosite to a proxy in proxies.conf, restart proxy.
#>
[CmdletBinding()]
param(
    [string]$Geosite = $env:PROXIES_CFG_GEOSITE,
    [string]$Proxy  = $env:PROXIES_CFG_PROXY
)
. "$PSScriptRoot\common.ps1"

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Assert-Admin

if (-not (Test-Path $ProxiesConf)) { Write-Error "$ProxiesConf not found"; exit 1 }
Invoke-GitPullIfClean

if ([string]::IsNullOrWhiteSpace($Geosite)) {
    $Geosite = Read-Host 'Enter geosite (e.g. booking)'
}
$Proxy = Select-RoutingProxy $Proxy

$archive = Join-Path $GeodataDir 'sing-box.zip'
$convertArgs = @(
    (Join-Path $RepoRoot 'shared\extract_rule_sets.py'),
    $archive, $RuleSetDir, $ProxiesConf, "--geosite=$Geosite"
)
Invoke-Python -Arguments $convertArgs

$addArgs = @(
    (Join-Path $RepoRoot 'shared\proxies_conf.py'),
    'add-geosite', $Proxy, $Geosite, $ProxiesConf
)
Invoke-Python -Arguments $addArgs

Invoke-GitCommitAndPush "chore(routing): add geosite $Geosite to $Proxy"

Write-Host 'Restarting proxy...'
Restart-Proxy
