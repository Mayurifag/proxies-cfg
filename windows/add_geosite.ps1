#Requires -Version 7.0
#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$Geosite = $env:PROXIES_CFG_GEOSITE, [string]$Proxy = $env:PROXIES_CFG_PROXY)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Edit-Route add-geosite $Geosite $Proxy
