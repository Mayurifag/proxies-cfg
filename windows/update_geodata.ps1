#Requires -Version 7.0
#Requires -PSEdition Core
. "$PSScriptRoot\common.ps1"
. (Join-Path $PSScriptRoot '..\shared\constants.ps1')
<#
.SYNOPSIS
    Download the upstream sing-box rule-set archive (24h TTL) and extract the
    configured categories.
#>
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Invoke-Python -Arguments @((Join-Path $RepoRoot 'shared\rotate_logs.py'), $RuntimeDir)

if (-not (Test-Path $GeodataDir)) { New-Item -ItemType Directory -Path $GeodataDir | Out-Null }
if (-not (Test-Path $RuleSetDir)) { New-Item -ItemType Directory -Path $RuleSetDir | Out-Null }

$Archive = Join-Path $GeodataDir 'sing-box.zip'
$Temporary = "$Archive.$([guid]::NewGuid().ToString('N')).tmp"

function Test-NeedsUpdate {
    param([string]$Path)
    $item = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue
    return -not $item -or $item.Length -eq 0 -or $item.LastWriteTime -lt (Get-Date).AddDays(-1)
}

try {
    if (Test-NeedsUpdate $Archive) {
        try {
            Write-Phase 'geodata' 'downloading sing-box rule sets'
            if (-not (Test-GithubAuth)) { throw 'Authenticated gh unavailable.' }
            $tag = Get-GithubLatestTag -Repo $GeodataRepo
            if (-not $tag) { throw 'Could not resolve the geodata release.' }
            Invoke-GithubReleaseDownload -Repo $GeodataRepo -Tag $tag -Asset 'sing-box.zip' -Destination $Temporary
            Invoke-Python -Arguments @((Join-Path $RepoRoot 'shared\extract_rule_sets.py'), $Temporary, $RuleSetDir, $ProxiesConf, '--check-archive') | Out-Null
            [System.IO.File]::Move($Temporary, $Archive, $true)
            return
        } catch {
            if (-not (Test-Path $Archive) -or (Get-Item $Archive).Length -eq 0) { throw }
            Write-Phase 'geodata' 'update failed; using the cached archive'
        }
    }
    Invoke-Python -Arguments @((Join-Path $RepoRoot 'shared\extract_rule_sets.py'), $Archive, $RuleSetDir, $ProxiesConf) | Out-Null
} finally {
    Remove-Item $Temporary -Force -ErrorAction SilentlyContinue
}
