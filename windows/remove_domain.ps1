#Requires -Version 7.0
#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$Domain = $env:PROXIES_CFG_DOMAIN)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\common.ps1"
Edit-Route remove-domain $Domain
