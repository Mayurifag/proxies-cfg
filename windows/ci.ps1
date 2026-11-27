#Requires -Version 7.0
#Requires -PSEdition Core
<#
.SYNOPSIS
    Lightweight CI for Windows: PowerShell parser + JSON lint.
.DESCRIPTION
    Heavy e2e lives in `make test` and requires admin + network.
    Mirrors macos/ci.sh.
#>
. "$PSScriptRoot\common.ps1" -SkipUnlock

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$failed = 0

foreach ($f in Get-ChildItem -Path (Join-Path $RepoRoot 'windows'), (Join-Path $RepoRoot 'shared') -Filter '*.ps1' -File) {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        Write-Host "PARSE FAIL: $($f.FullName)" -ForegroundColor Red
        $errors | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        $failed++
    }
}

if (-not (Test-GitCryptLocked $SecretsFile)) {
    try {
        $secrets = Get-Content -LiteralPath $SecretsFile -Raw | ConvertFrom-Json -AsHashtable -NoEnumerate
        if ($secrets -isnot [System.Collections.IDictionary]) { throw 'Expected a JSON object.' }
    } catch {
        Write-Host 'JSON FAIL: secrets.json is not a readable JSON object.' -ForegroundColor Red
        $failed++
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error 'uv required (https://astral.sh/uv).'
    exit 1
}
& uv run ruff check (Join-Path $RepoRoot 'shared')
if ($LASTEXITCODE -ne 0) { $failed++ }
& uv run ruff format --check (Join-Path $RepoRoot 'shared')
if ($LASTEXITCODE -ne 0) { $failed++ }
& uv run --quiet python -m unittest discover -s (Join-Path $RepoRoot 'shared') -p 'test_*.py'
if ($LASTEXITCODE -ne 0) { $failed++ }

if (-not (Test-GitCryptLocked $ProxiesConf)) {
    $tagsArgs = @((Join-Path $RepoRoot 'shared\proxies_conf.py'), 'tags', $ProxiesConf)
    try {
        Invoke-Python -Arguments $tagsArgs | Out-Null
    } catch {
        Write-Host "PROXIES.CONF FAIL: $_" -ForegroundColor Red
        $failed++
    }

    if (Get-Command git-crypt -ErrorAction SilentlyContinue) {
        $crypt = & git-crypt status 2>&1
        if ($crypt -cmatch 'NOT ENCRYPTED') {
            Write-Host "GIT-CRYPT FAIL: tracked file is staged plaintext. Run 'git-crypt status -f'." -ForegroundColor Red
            $failed++
        }
    }
} else {
    Write-Host '[windows] proxies.conf locked — skipping plaintext-dependent checks'
}

if ($failed -gt 0) {
    Write-Error "windows ci: $failed file(s) failed"
    exit 1
}

Write-Output 'windows ci: PowerShell parse + JSON + ruff + git-crypt pass'
