#Requires -Version 7.0
#Requires -PSEdition Core
#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Add a domain to a proxy in proxies.conf, restart proxy.
#>
[CmdletBinding()]
param(
    [string]$Domain = $env:PROXIES_CFG_DOMAIN,
    [string]$Proxy  = $env:PROXIES_CFG_PROXY
)
. "$PSScriptRoot\common.ps1"

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Assert-Admin

if (-not (Test-Path $ProxiesConf)) { Write-Error "$ProxiesConf not found"; exit 1 }
Invoke-GitPullIfClean

if ([string]::IsNullOrWhiteSpace($Domain)) {
    $Domain = Read-Host 'Enter domain (e.g. example.com)'
}
$Domain = Format-Domain $Domain

$Proxy = Select-RoutingProxy $Proxy

$addArgs = @(
    (Join-Path $RepoRoot 'shared\proxies_conf.py'),
    'add-domain', $Proxy, $Domain, $ProxiesConf
)
Invoke-Python -Arguments $addArgs

Invoke-GitCommitAndPush "chore(routing): add $Domain to $Proxy"

Write-Host 'Restarting proxy...'
Restart-Proxy
