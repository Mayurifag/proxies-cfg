#Requires -Version 7.0
#Requires -PSEdition Core
#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Full integration test for sing-box-extended TUN proxy on Windows.
    Mirrors shared/test_core.sh: teardown -> verify direct -> setup -> verify all.
#>
. "$PSScriptRoot\common.ps1"
. (Join-Path $PSScriptRoot '..\shared\constants.ps1')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:pass = 0
$script:fail = 0

function Write-Result {
    param([string]$Name, [bool]$Passed, [string]$Detail = '')
    if ($Passed) {
        Write-Host "[test] PASS: $Name" -ForegroundColor Green
        $script:pass++
    } else {
        Write-Host "[test] FAIL: $Name $(if ($Detail) {"- $Detail"})" -ForegroundColor Red
        $script:fail++
    }
}

$originalMode = Get-ProxyMode
$mode = if ($env:PROXIES_CFG_MODE) { $env:PROXIES_CFG_MODE } else { $originalMode }
$taskBeforeTest = Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction SilentlyContinue
$restoreNeeded = $taskBeforeTest -and $taskBeforeTest.State -eq 'Running'
try {
    Write-Host '=== Phase: teardown ===' -ForegroundColor Cyan
    & "$PSScriptRoot\teardown.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'Proxy teardown failed.' }

    Write-Host '=== Verify: proxy down ===' -ForegroundColor Cyan
    $d = Test-Outbound $DirectTestUrl
    $i = Test-Outbound $ProxyItTestUrl
    $r = Test-Outbound $ProxyRuTestUrl
    Write-Result 'direct (checkip) non-empty' ([bool]$d)
    if ($d -and $i) { Write-Result 'eth0 == checkip (proxy down)'  ($i -eq $d) -Detail "eth0=$i checkip=$d" }
    if ($d -and $r) { Write-Result 'ident == checkip (proxy down)' ($r -eq $d) -Detail "ident=$r checkip=$d" }

    Write-Host '=== Phase: setup ===' -ForegroundColor Cyan
    & "$PSScriptRoot\setup.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'Proxy setup failed.' }
    if ((Get-ProxyMode) -ne $mode) { throw "Setup did not restore $mode mode." }
    $restoreNeeded = $false
} finally {
    if ($restoreNeeded) {
        Write-Warning 'Restoring the previously running proxy after failed or interrupted test setup.'
        $requestedMode = $env:PROXIES_CFG_MODE
        try {
            $env:PROXIES_CFG_MODE = $originalMode
            & "$PSScriptRoot\setup.ps1"
            if ($LASTEXITCODE -ne 0) { throw 'Proxy restoration failed; run make setup.' }
        } finally { $env:PROXIES_CFG_MODE = $requestedMode }
    }
}

$logStart = if (Test-Path $SingboxLog) { (Get-Content $SingboxLog | Measure-Object -Line).Lines } else { 0 }

Write-Host '=== Verify: pre-flight ===' -ForegroundColor Cyan
Write-Result 'sing-box process running' ([bool](Get-Process -Name 'sing-box' -ErrorAction SilentlyContinue))
Write-Result "$TunAdapterName adapter present" ([bool](Get-NetAdapter -Name $TunAdapterName -ErrorAction SilentlyContinue))

Write-Host "=== Verify: $mode exit addresses ===" -ForegroundColor Cyan
$directIp = Test-Outbound $DirectTestUrl
$itIp     = Test-Outbound $ProxyItTestUrl
$ruIp     = Test-Outbound $ProxyRuTestUrl
Write-Result 'direct IP non-empty'   ([bool]$directIp)
Write-Result 'proxy_it IP non-empty' ([bool]$itIp)
Write-Result 'proxy_ru IP non-empty' ([bool]$ruIp)
if ($mode -ne 'normal') {
    Write-Result 'travel exit differs from proxy down' ($itIp -ne $d)
    Write-Result 'all probes use travel exit' ($directIp -eq $itIp -and $ruIp -eq $itIp)
} elseif ($directIp -and $itIp -and $ruIp) {
    Write-Host "[test] IPs: direct=$directIp it=$itIp ru=$ruIp" -ForegroundColor DarkGray
    Write-Result 'direct != proxy_it'   ($directIp -ne $itIp) -Detail "both=$directIp"
    Write-Result 'direct != proxy_ru'   ($directIp -ne $ruIp) -Detail "both=$directIp"
    Write-Result 'proxy_it != proxy_ru' ($itIp     -ne $ruIp) -Detail "both=$itIp"
}

Write-Host '=== Verify: HTTP/3 routing without fallback ===' -ForegroundColor Cyan
if ((& curl.exe -V) -match 'HTTP3') {
    $quicIt = & curl.exe -4 -fsS --http3-only --max-time 15 $ProxyItHttp3TestUrl
    $quicItExit = $LASTEXITCODE
    $quicItIp = @($quicIt | Where-Object { $_ -match '^ip=' } | ForEach-Object { $_.Substring(3) }) -join ''
    Write-Result 'proxy_it HTTP/3 exit matches TLS' ($quicItExit -eq 0 -and $quicItIp -eq $itIp)
    $quicRu = & curl.exe -4 -fsS --http3-only --max-time 15 $ProxyRuTestUrl
    Write-Result 'proxy_ru HTTP/3 exit matches TLS' ($LASTEXITCODE -eq 0 -and ([string]$quicRu).Trim() -eq $ruIp)
} else {
    Write-Host 'HTTP/3 checks skipped: curl.exe lacks HTTP3 support.'
}

$sshTestCmd = (Get-Content $SecretsFile -Raw | ConvertFrom-Json).PSObject.Properties['ssh_test_command']
if ($mode -eq 'normal' -and $sshTestCmd -and $sshTestCmd.Value) {
    Write-Host '=== Verify: SSH to deploy host (direct routing) ===' -ForegroundColor Cyan
    $tokens = @($sshTestCmd.Value -split '\s+' | Where-Object { $_ })
    $exe = $tokens[0]
    $sshArgs = @()
    if ($tokens.Length -gt 1) {
        $sshArgs += $tokens[1..($tokens.Length - 1)]
    }
    $sshArgs += @('-o','BatchMode=yes','-o','ConnectTimeout=5','true')
    $proc = Start-Process -FilePath $exe -ArgumentList $sshArgs -PassThru -NoNewWindow
    if ($proc.WaitForExit(10000)) {
        Write-Result "$($sshTestCmd.Value) ok" ($proc.ExitCode -eq 0) -Detail "exit=$($proc.ExitCode)"
    } else {
        $proc.Kill()
        Write-Result "$($sshTestCmd.Value) ok" $false -Detail 'timeout 10s (TUN may eat server IP)'
    }
}

$config = Get-Content $SingboxConfig -Raw | ConvertFrom-Json -AsHashtable
if ($ruIp -and ($config.route.rule_set | Where-Object { $_.tag -ceq 'geosite-ru-available-only-inside' })) {
    Write-Host '=== Verify: ru-available-only-inside routing ===' -ForegroundColor Cyan
    $probeIp = $null
    try {
        $resp = & curl.exe -4 -fsS --max-time 15 $RuInsideProbeUrl
        if ($LASTEXITCODE -eq 0 -and ($resp -join "`n") -match '(\d{1,3}(?:\.\d{1,3}){3})') { $probeIp = $matches[1] }
    } catch { }
    if ($probeIp) {
        Write-Result 'showip.net (non-.ru) routed via proxy_ru' ($probeIp -eq $ruIp) -Detail "got=$probeIp ru=$ruIp"
    } else {
        Write-Result 'showip.net reachable' $false -Detail 'no IP parsed from response'
    }
}

Write-Host '=== Verify: DNS uses fake IPv4 before address-family routing ===' -ForegroundColor Cyan
$geositeDnsRule = @($config.dns.rules | Where-Object {
    $_['server'] -eq 'fakeip' -and ('A' -in $_['query_type']) -and -not $_.Contains('domain_suffix') -and -not $_.Contains('rule_set')
})
Write-Result 'dns: global fake IPv4 rule exists' ($geositeDnsRule.Count -gt 0)

$fakeIpv4 = $false
try {
    $answers = Resolve-DnsName -Name 'example.com.' -Type A -Server $TunInet `
        -DnsOnly -NoHostsFile -QuickTimeout
    $fakeIpv4 = [bool]($answers | Where-Object { $_.Type -eq 'A' -and $_.IPAddress -match '^198\.(18|19)\.' })
} catch { }
Write-Result 'sing-box DNS returns fake IPv4 for example.com' $fakeIpv4

Write-Host '=== Verify: log scan ===' -ForegroundColor Cyan
if (Test-Path $SingboxLog) {
    $suspicious = @(Select-String -Path $SingboxLog -Pattern 'WARN|ERROR|FATAL|panic' -CaseSensitive:$false -ErrorAction SilentlyContinue | Where-Object { $_.LineNumber -gt $logStart })
    Write-Result 'log: no new WARN/ERROR/FATAL/panic' ($suspicious.Count -eq 0) -Detail "lines=$($suspicious.Count)"
    if ($suspicious.Count -gt 0) { $suspicious | Select-Object -First 5 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkYellow } }
} else {
    Write-Result "log: $SingboxLog exists" $false
}

Write-Output "=== Results: $($script:pass) passed, $($script:fail) failed ==="
if ($script:fail -gt 0) { Write-Output '=== FAIL ==='; exit 1 }
Write-Output '=== PASS ==='
exit 0
