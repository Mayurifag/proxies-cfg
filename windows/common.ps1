#Requires -Version 7.0
#Requires -PSEdition Core
<#
.SYNOPSIS
    Shared helpers for Windows PS1 scripts (sing-box-extended TUN proxy).
    Dot-source this file; do NOT run it directly.
#>

param([switch]$SkipUnlock)

$Script:RepoRoot   = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Script:RuntimeDir = Join-Path $PSScriptRoot 'runtime'
$Script:SingboxDir = Join-Path $RuntimeDir 'bin'
$Script:SingboxExe = Join-Path $SingboxDir 'sing-box.exe'
$Script:SingboxConfig = Join-Path $RuntimeDir 'config.json'
$Script:SingboxLog = Join-Path $RuntimeDir 'singbox.log'
$Script:RuleSetDir = Join-Path $RuntimeDir 'rule-sets'
$Script:GeodataDir = Join-Path $RuntimeDir 'geodata'
$Script:ProxiesConf = Join-Path $RepoRoot 'proxies.conf'
$Script:SecretsFile = Join-Path $RepoRoot 'secrets.json'
$Script:TaskNameSingbox = 'proxies-cfg-singbox'
$Script:TaskNameGeodata = 'proxies-cfg-geodata'
$Script:TunAdapterName = 'singbox_tun'

function Test-GitCryptLocked {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $magic = [byte[]](Get-Content -LiteralPath $Path -AsByteStream -TotalCount 10)
    return $magic -and $magic.Length -eq 10 -and $magic[0] -eq 0 -and $magic[9] -eq 0 -and
        [System.Text.Encoding]::ASCII.GetString($magic[1..8]) -ceq 'GITCRYPT'
}

function Assert-Unlocked {
    foreach ($f in @($SecretsFile, $ProxiesConf)) {
        if (-not (Test-GitCryptLocked $f)) { continue }
        if (-not (Get-Command git-crypt -ErrorAction SilentlyContinue)) {
            throw "$f is git-crypt-locked and git-crypt is not installed."
        }
        Write-Host "[common] git-crypt locked -> running 'git-crypt unlock'" -ForegroundColor Yellow
        Push-Location $RepoRoot
        try {
            & git-crypt unlock
            $unlockExit = $LASTEXITCODE
        } finally { Pop-Location }
        if ($unlockExit -ne 0) {
            throw "'git-crypt unlock' failed (working tree dirty? gpg agent?)."
        }
        return
    }
}

function Get-ProxyMode {
    if (-not (Test-Path -LiteralPath $SingboxConfig)) { return 'normal' }
    $mode = & jq -er -f (Join-Path $RepoRoot 'shared/config_status.jq') $SingboxConfig
    if ($LASTEXITCODE -ne 0) { throw 'Cannot determine installed proxy mode.' }
    return $mode
}

function Write-Phase {
    param([string]$Script, [string]$Message, [string]$Color = 'DarkGray')
    Write-Host "[$Script] $Message" -ForegroundColor $Color
}

function Invoke-Python {
    param([Parameter(Mandatory)][string[]]$Arguments)
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'uv not found. Install via `winget install astral-sh.uv`.'
    }
    $global:LASTEXITCODE = 0
    Push-Location $RepoRoot
    try {
        $output = & uv run --quiet python @Arguments
    } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) {
        throw "Python failed (exit $LASTEXITCODE)"
    }
    return $output
}

function Install-ProxyRuntime {
    param([Parameter(Mandatory)][string]$Destination)
    $mode = if ($env:PROXIES_CFG_MODE) { $env:PROXIES_CFG_MODE } else { Get-ProxyMode }
    $arguments = @('shared/releases.py', $RuntimeDir, '--install', 'windows-amd64', '--destination', $Destination)
    if ($mode -ne 'normal') { $arguments += '--skip-geodata' }
    Invoke-Python $arguments
}

function Build-SingboxConfig {
    param([string]$Binary = $SingboxExe, [string]$Destination = $SingboxConfig)
    if (-not (Test-Path $RuntimeDir)) { New-Item -ItemType Directory -Path $RuntimeDir | Out-Null }
    $json = (& "$PSScriptRoot\generate_config.ps1") -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'Config generation failed.' }
    $temporary = "$SingboxConfig.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [System.IO.File]::WriteAllText($temporary, $json, [System.Text.UTF8Encoding]::new($false))
        & $Binary check -c $temporary
        if ($LASTEXITCODE -ne 0) { throw 'Generated sing-box config is invalid.' }
        [System.IO.File]::Move($temporary, $Destination, $true)
    } finally {
        if (Test-Path $temporary) { Remove-Item $temporary -Force }
    }
}

function Stop-ProxyTask {
    $task = Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction Stop
    if ($task.State -ne 'Running') { return }
    Stop-ScheduledTask -InputObject $task -ErrorAction Stop
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction Stop).State -eq 'Running') {
        if ((Get-Date) -ge $deadline) { throw 'Proxy task did not stop.' }
        Start-Sleep -Milliseconds 200
    }
}

function Start-ProxyTask {
    Start-ScheduledTask -TaskName $TaskNameSingbox
    $restarts = 0
    for ($i = 0; $i -lt 60; $i++) {
        $task = Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction Stop
        $adapter = Get-NetAdapter -Name $TunAdapterName -ErrorAction SilentlyContinue
        if ($task.State -eq 'Running' -and $adapter -and $adapter.Status -eq 'Up') {
            Clear-DnsClientCache -ErrorAction Stop
            return $adapter
        }
        if ($task.State -ne 'Running' -and $restarts -lt 2) {
            $restarts++
            Start-ScheduledTask -TaskName $TaskNameSingbox
        }
        Start-Sleep -Seconds 1
    }
    throw 'Proxy task and TUN adapter not ready within 60s'
}

function Restart-Proxy {
    param([switch]$Update, [scriptblock]$RegisterTasks)
    $stage = Join-Path $RuntimeDir ".restart-$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $stage | Out-Null
    $keepBackup = $false
    try {
        if ($Update -or $RegisterTasks) { Install-ProxyRuntime -Destination $stage | Out-Host }
        $binary = Join-Path $stage 'sing-box.exe'
        $files = @($SingboxConfig)
        if (Test-Path -LiteralPath $binary) {
            $files += $SingboxExe, (Join-Path $SingboxDir '.version')
        } else { $binary = $SingboxExe }
        Build-SingboxConfig -Binary $binary -Destination (Join-Path $stage 'config.json') | Out-Host
        $replaced = @()
        $createdTasks = @()
        $previous = Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction SilentlyContinue
        if (-not $previous -and -not $RegisterTasks) { throw 'Proxy task not installed. Run make setup.' }
        try {
            if ($previous) { Stop-ProxyTask }
            foreach ($file in $files) {
                $name = [IO.Path]::GetFileName($file)
                $candidate = Join-Path $stage $name
                if (Test-Path -LiteralPath $file) {
                    [IO.File]::Replace($candidate, $file, (Join-Path $stage "old-$name"))
                } else {
                    [IO.File]::Move($candidate, $file)
                }
                $replaced += $file
            }
            if ($RegisterTasks) {
                $existing = @(Get-ScheduledTask -TaskName $TaskNameSingbox, $TaskNameGeodata -ErrorAction SilentlyContinue |
                    Select-Object -ExpandProperty TaskName)
                & $RegisterTasks | ForEach-Object {
                    if ($_.TaskName -notin $existing) { $createdTasks += $_ }
                }
            }
            Start-ProxyTask
        } catch {
            $keepBackup = $true
            Write-Warning 'Activation failed; restoring the previous proxy.'
            if ($previous -or (Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction SilentlyContinue)) {
                Stop-ProxyTask
            }
            foreach ($task in $createdTasks) {
                Unregister-ScheduledTask -InputObject $task -Confirm:$false -ErrorAction Stop
            }
            foreach ($file in $replaced) {
                $old = Join-Path $stage "old-$([IO.Path]::GetFileName($file))"
                if (Test-Path -LiteralPath $old) { [IO.File]::Move($old, $file, $true) }
                else { Remove-Item -LiteralPath $file -Force }
            }
            $keepBackup = $false
            if ($previous -and $previous.State -eq 'Running') { $null = Start-ProxyTask }
            throw
        }
    } finally {
        if ($keepBackup) { Write-Warning "Recovery files retained at $stage" }
        else { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
}

function Edit-Route {
    param([string]$Operation, [string]$Value, [string]$Proxy)
    if (-not (Test-Path $ProxiesConf)) { throw "$ProxiesConf not found" }
    Invoke-GitPullIfClean
    $original = (Get-FileHash -LiteralPath $ProxiesConf).Hash
    $geosite = $Operation -eq 'add-geosite'
    if ([string]::IsNullOrWhiteSpace($Value)) {
        $Value = if ($geosite) { Read-Host 'Enter geosite (e.g. booking)' } else { Read-Host 'Enter domain (e.g. example.com)' }
    }
    $editor = Join-Path $RepoRoot 'shared/proxies_conf.py'
    $edit = @($editor, $Operation)
    if ($Operation -ne 'remove-domain') {
        if ([string]::IsNullOrWhiteSpace($Proxy)) {
            $Proxy = Invoke-Python @($editor, 'select-tag', $ProxiesConf)
        } elseif ($Proxy -match '^[0-9]+$') {
            $Proxy = Invoke-Python @($editor, 'select-tag', $ProxiesConf, $Proxy)
        }
        $edit += $Proxy
        if ($geosite) {
            Invoke-Python @((Join-Path $RepoRoot 'shared/extract_rule_sets.py'), (Join-Path $GeodataDir 'sing-box.zip'), $RuleSetDir, $ProxiesConf, '--binary', $SingboxExe, "--geosite=$Value")
        }
    }
    $stage = Join-Path $RepoRoot ".route.$([guid]::NewGuid().ToString('N'))"
    $backup = Join-Path $stage 'proxies.conf'
    $candidate = Join-Path $stage 'candidate'
    $keepBackup = $false
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        [IO.File]::Copy($ProxiesConf, $candidate)
        if ($original -ne (Get-FileHash -LiteralPath $candidate).Hash) {
            throw 'Routing changed during the edit.'
        }
        Invoke-Python ($edit + @($Value, $candidate))
        $edited = (Get-FileHash -LiteralPath $candidate).Hash
        if ($edited -eq $original) { return }
        if ($original -ne (Get-FileHash -LiteralPath $ProxiesConf).Hash) {
            throw 'Routing changed during the edit.'
        }
        $activated = $false
        try {
            [IO.File]::Replace($candidate, $ProxiesConf, $backup)
            $null = Restart-Proxy
            $activated = $true
            if ($edited -ne (Get-FileHash -LiteralPath $ProxiesConf).Hash) {
                throw 'Routing changed during restart; skipping auto-commit.'
            }
        } finally {
            if (-not $activated -and (Test-Path -LiteralPath $backup)) {
                $keepBackup = $true
                if ($edited -eq (Get-FileHash -LiteralPath $ProxiesConf).Hash) {
                    [IO.File]::Move($backup, $ProxiesConf, $true)
                    $keepBackup = $false
                }
            }
        }
    } finally {
        if ($keepBackup) { Write-Warning "Routing backup retained at $backup" }
        else { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
    Invoke-GitCommitAndPush "chore(routing): $Operation"
}

function Invoke-GitPullIfClean {
    param([string]$Path = $RepoRoot)
    if ($env:NO_GIT) { return }
    Push-Location $Path
    try {
        & git diff --quiet -- proxies.conf
        if ($LASTEXITCODE -eq 0) { & git diff --cached --quiet -- proxies.conf }
        if ($LASTEXITCODE -ne 0) {
            throw 'Cannot auto-commit proxies.conf with existing changes or an unreadable Git state.'
        }
        $branch = & git rev-parse --abbrev-ref HEAD 2>$null
        if ($LASTEXITCODE -ne 0) { return }
        $default = & git symbolic-ref --short refs/remotes/origin/HEAD 2>$null
        if ($LASTEXITCODE -ne 0) { return }
        if ($branch -and "origin/$branch" -ceq $default) {
            & git diff --quiet
            if ($LASTEXITCODE -eq 1) { return }
            if ($LASTEXITCODE -ne 0) { throw "git diff --quiet failed (exit $LASTEXITCODE)" }
            & git diff --cached --quiet
            if ($LASTEXITCODE -eq 1) { return }
            if ($LASTEXITCODE -ne 0) { throw "git diff --cached --quiet failed (exit $LASTEXITCODE)" }
            $unpushed = & git rev-list -1 "origin/${branch}..HEAD" 2>$null
            if ($LASTEXITCODE -ne 0) { return }
            if (-not $unpushed) {
                Write-Host 'Pulling latest changes...'
                & git pull --ff-only
                if ($LASTEXITCODE -ne 0) { throw "git pull --ff-only failed (exit $LASTEXITCODE)" }
            }
        }
    } finally { Pop-Location }
}

function Invoke-GitCommitAndPush {
    param([string]$CommitMessage, [string]$Path = $RepoRoot)
    if ($env:NO_GIT) { return }
    Push-Location $Path
    try {
        & git diff --quiet HEAD -- proxies.conf
        $diffExit = $LASTEXITCODE
        if ($diffExit -eq 0) { return }
        if ($diffExit -ne 1) { throw "git diff HEAD -- proxies.conf failed (exit $diffExit)" }

        & git add proxies.conf
        if ($LASTEXITCODE -ne 0) { throw "git add proxies.conf failed (exit $LASTEXITCODE)" }
        & git commit -m $CommitMessage -- proxies.conf
        if ($LASTEXITCODE -ne 0) { throw "git commit failed (exit $LASTEXITCODE)" }
        & git push
        if ($LASTEXITCODE -ne 0) { throw "git push failed (exit $LASTEXITCODE)" }
        Write-Host 'Changes committed and pushed.'
    } finally { Pop-Location }
}

function Test-Outbound {
    param([string]$Url)
    try {
        $response = & curl.exe -4 -fsS --max-time 15 $Url
        $ip = ($response -join "`n").Trim()
        if ($LASTEXITCODE -eq 0 -and $ip -match '^\d+\.\d+\.\d+\.\d+$' -and [ipaddress]$ip) { return $ip }
        return $null
    } catch {
        return $null
    }
}

if (-not $SkipUnlock) { Assert-Unlocked }
