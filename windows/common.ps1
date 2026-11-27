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

function Assert-Admin {
    $principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Error 'Run as Administrator.'
        exit 1
    }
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
        throw "Python failed (exit $LASTEXITCODE): $($Arguments -join ' ')"
    }
    return $output
}

function Invoke-GhToFile {
    param([string[]]$Arguments, [string]$Destination, [int]$TimeoutMilliseconds = -1, [switch]$AllowEmpty)
    $gh = Get-Command gh -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $gh) { return $false }
    $info = [System.Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $gh.Source
    $info.UseShellExecute = $false
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.Environment['GH_TELEMETRY'] = '0'
    $info.Environment['GH_PROMPT_DISABLED'] = '1'
    $info.Environment['GH_NO_UPDATE_NOTIFIER'] = '1'
    foreach ($argument in $Arguments) { $info.ArgumentList.Add($argument) }
    $process = [System.Diagnostics.Process]::new()
    $process.StartInfo = $info
    $stream = $null
    try {
        $stream = [System.IO.File]::Open($Destination, [System.IO.FileMode]::Create)
        if (-not $process.Start()) { return $false }
        $discard = $process.StandardError.ReadToEndAsync()
        if ($TimeoutMilliseconds -ge 0) {
            $copy = $process.StandardOutput.BaseStream.CopyToAsync($stream)
            if (-not $process.WaitForExit($TimeoutMilliseconds)) {
                $process.Kill($true)
                $process.WaitForExit()
                [void]$copy.GetAwaiter().GetResult()
                [void]$discard.GetAwaiter().GetResult()
                return $false
            }
            [void]$copy.GetAwaiter().GetResult()
        } else {
            $process.StandardOutput.BaseStream.CopyTo($stream)
            $process.WaitForExit()
        }
        [void]$discard.GetAwaiter().GetResult()
        $stream.Flush()
        return $process.ExitCode -eq 0 -and ($AllowEmpty -or $stream.Length -gt 0)
    } catch {
        return $false
    } finally {
        if ($stream) { $stream.Dispose() }
        $process.Dispose()
    }
}

function Test-GithubAuth {
    $temporary = [System.IO.Path]::GetTempFileName()
    try {
        return (Invoke-GhToFile -Arguments @('auth', 'status', '--active', '--hostname', 'github.com') -Destination $temporary -TimeoutMilliseconds 5000 -AllowEmpty)
    } finally { Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue }
}

function Get-GithubLatestTag {
    param([string]$Repo)
    $temporary = [System.IO.Path]::GetTempFileName()
    try {
        if (Invoke-GhToFile -Arguments @('api', '--hostname', 'github.com', "repos/$Repo/releases/latest", '--jq', '.tag_name') -Destination $temporary -TimeoutMilliseconds 5000) {
            $tag = (Get-Content -LiteralPath $temporary -Raw).Trim()
            if ($tag -cmatch '^v?[0-9][0-9A-Za-z._+-]*$') { return $tag }
        }
    } finally { Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue }

    Write-Phase 'github' 'authenticated gh release lookup failed'
    return $null
}

function Invoke-GithubReleaseDownload {
    param([string]$Repo, [string]$Tag, [string]$Asset, [string]$Destination)
    if (Invoke-GhToFile -Arguments @('release', 'download', $Tag, '--repo', "github.com/$Repo", '--pattern', $Asset, '--output', '-') -Destination $Destination) { return }
    throw "authenticated gh failed downloading $Asset"
}

function Install-Singbox {
    foreach ($d in $RuntimeDir, $SingboxDir) {
        if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null }
    }
    $sentinel = Join-Path $SingboxDir '.version'
    $current  = if (Test-Path $sentinel) { (Get-Content $sentinel -Raw).Trim() } else { '' }

    $tag = if (Test-GithubAuth) { Get-GithubLatestTag -Repo $SingboxRepo }

    if (-not $tag) {
        if (Test-Path -LiteralPath $SingboxExe -PathType Leaf) {
            Write-Phase 'install_singbox' 'GitHub release lookup failed; using the local binary'
            return
        }
        Write-Error 'github unreachable and no local binary'; exit 1
    }
    $resolved = $tag -creplace '^v', ''

    if ((Test-Path $SingboxExe) -and $current -eq $resolved) {
        Write-Phase 'install_singbox' "up to date ($resolved)"
        return
    }

    if ($current) {
        Write-Phase 'install_singbox' "updating $current -> $resolved"
    } else {
        Write-Phase 'install_singbox' "installing $resolved"
    }

    $asset = "sing-box-$resolved-windows-amd64.zip"
    $stage = Join-Path $RuntimeDir ".sing-box-$([guid]::NewGuid().ToString('N'))"
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        $zipPath = Join-Path $stage $asset
        $installSource = Join-Path $stage 'extracted'
        try {
            Write-Phase 'install_singbox' "downloading $asset"
            Invoke-GithubReleaseDownload -Repo $SingboxRepo -Tag $tag -Asset $asset -Destination $zipPath
            Expand-Archive -LiteralPath $zipPath -DestinationPath $installSource -ErrorAction Stop
            $nested = Join-Path $installSource "sing-box-$resolved-windows-amd64"
            if (Test-Path (Join-Path $nested 'sing-box.exe')) { $installSource = $nested }
            $binary = Join-Path $installSource 'sing-box.exe'
            if (-not (Test-Path -LiteralPath $binary -PathType Leaf)) { throw 'sing-box.exe missing after extract' }
        } catch {
            if (-not (Test-Path -LiteralPath $SingboxExe -PathType Leaf)) { throw }
            Write-Phase 'install_singbox' 'sing-box download or extraction failed; using the local binary'
            return
        }
        try {
            [System.IO.File]::Move($binary, $SingboxExe, $true)
        } catch [System.IO.IOException] {
            throw 'Could not replace sing-box.exe. If the proxy is running, use make restart to update it.'
        }
        Set-Content -LiteralPath $sentinel -Value $resolved -NoNewline
    } finally {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}

function Build-SingboxConfig {
    if (-not (Test-Path $RuntimeDir)) { New-Item -ItemType Directory -Path $RuntimeDir | Out-Null }
    $json = (& "$PSScriptRoot\generate_config.ps1") -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'Config generation failed.' }
    $temporary = "$SingboxConfig.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [System.IO.File]::WriteAllText($temporary, $json, [System.Text.UTF8Encoding]::new($false))
        & $SingboxExe check -c $temporary
        if ($LASTEXITCODE -ne 0) { throw 'Generated sing-box config is invalid.' }
        [System.IO.File]::Move($temporary, $SingboxConfig, $true)
    } finally {
        if (Test-Path $temporary) { Remove-Item $temporary -Force }
    }
}

function Restart-Proxy {
    Build-SingboxConfig
    $task = Get-ScheduledTask -TaskName $TaskNameSingbox
    if ($task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
    Start-ScheduledTask -TaskName $TaskNameSingbox
}

function Format-Domain {
    param([string]$Domain)
    if ($Domain -match '^domain:') { $Domain = $Domain -replace '^domain:', '' }
    $Domain = $Domain -replace '^https?://', ''
    $Domain = ($Domain -split '/')[0]
    return $Domain
}

function Select-RoutingProxy {
    param([string]$Proxy)
    $interactive = [string]::IsNullOrWhiteSpace($Proxy)
    # The editor validates exact tag names in the same pass that applies the edit.
    if (-not $interactive -and $Proxy -notmatch '^[0-9]+$') { return $Proxy }

    $tags = @(Invoke-Python -Arguments @((Join-Path $RepoRoot 'shared\proxies_conf.py'), 'tags', $ProxiesConf))
    if ($tags.Count -eq 0) { throw 'No proxy tags found' }
    if ($interactive) {
        Write-Host 'Available proxy tags:'
        for ($i = 0; $i -lt $tags.Count; $i++) { Write-Host "  $($i+1)) $($tags[$i])" }
    } elseif ($tags -ccontains $Proxy) {
        return $Proxy
    }
    do {
        if ($interactive) {
            $Proxy = Read-Host "Select proxy by number (1-$($tags.Count))"
            if ($null -eq $Proxy) { throw 'No proxy selected' }
        }
        $number = $Proxy.TrimStart('0')
        for ($i = 0; $i -lt $tags.Count; $i++) {
            if ($number -ceq [string]($i + 1)) { return $tags[$i] }
        }
        if ($interactive) { Write-Host 'Invalid selection.' }
    } while ($interactive)
    throw "Invalid proxy: $Proxy. Valid: $($tags -join ', ')"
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
        if ($LASTEXITCODE -eq 0) { return ($response -join "`n").Trim() }
        return $null
    } catch {
        return $null
    }
}

if (-not $SkipUnlock) { Assert-Unlocked }
