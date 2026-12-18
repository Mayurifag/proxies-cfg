#Requires -Version 7.0
#Requires -PSEdition Core
. "$PSScriptRoot\common.ps1"
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Invoke-Python @('shared/releases.py', $RuntimeDir)
