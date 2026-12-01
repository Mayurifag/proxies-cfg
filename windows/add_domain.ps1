#Requires -Version 7.0
#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$Domain = $env:PROXIES_CFG_DOMAIN, [string]$Proxy = $env:PROXIES_CFG_PROXY)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Edit-Route add-domain $Domain $Proxy
