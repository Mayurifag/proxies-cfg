#Requires -Version 7.0
#Requires -PSEdition Core
#Requires -RunAsAdministrator
param([switch]$Restart)
. "$PSScriptRoot\common.ps1"
. (Join-Path $PSScriptRoot '..\shared\constants.ps1')
<#
.SYNOPSIS
    Set up sing-box-extended TUN proxy on Windows.
.DESCRIPTION
    Downloads sing-box-extended, builds config from subscription URLs, registers
    a Scheduled Task that runs sing-box.exe at logon, waits for the WinTun
    adapter to come up. Idempotent: safe to re-run.
#>
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

foreach ($d in $RuntimeDir, $SingboxDir, $RuleSetDir, $GeodataDir) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d | Out-Null }
}

Start-Transcript -Path (Join-Path $RuntimeDir 'setup.log') -Append | Out-Null

Write-Phase 'setup' 'Prepare sing-box and rule sets'
$task = Get-ScheduledTask -TaskName $TaskNameSingbox -ErrorAction SilentlyContinue
if ($Restart -and $task -and (Test-Path $SingboxConfig) -and (Test-Path $SingboxExe)) {
    $null = Restart-Proxy -Update
    exit 0
}

$adapter = Restart-Proxy -RegisterTasks {
    Write-Phase 'setup' 'Register Scheduled Tasks'
    $settings = @{ Hidden = $true; AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true; RestartCount = 99; RestartInterval = (New-TimeSpan -Minutes 1) }
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -RunLevel Highest
    $common = @{ Principal = $principal; Force = $true }

    $singboxAction  = New-ScheduledTaskAction -Execute $SingboxExe -Argument "run -c `"$SingboxConfig`"" -WorkingDirectory $RuntimeDir
    $singboxTrigger = New-ScheduledTaskTrigger -AtLogOn
    Register-ScheduledTask -TaskName $TaskNameSingbox -Action $singboxAction -Trigger $singboxTrigger -Settings (New-ScheduledTaskSettingsSet @settings -ExecutionTimeLimit ([TimeSpan]::Zero)) @common

    $geoExe = (Get-Command pwsh -ErrorAction Stop).Source
    $geoArgs = "-NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSScriptRoot\update_geodata.ps1`""
    $geoAction = New-ScheduledTaskAction -Execute $geoExe -Argument $geoArgs
    $geoTrigger = New-ScheduledTaskTrigger -Daily -At '03:00'
    Register-ScheduledTask -TaskName $TaskNameGeodata -Action $geoAction -Trigger $geoTrigger -Settings (New-ScheduledTaskSettingsSet @settings) @common
}

Write-Phase 'setup' 'Wait for default route via TUN'
$routeFound = $false
for ($i = 0; $i -lt 50; $i++) {
    $route = Get-NetRoute -InterfaceAlias $TunAdapterName -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue
    if ($route) { $routeFound = $true; break }
    Start-Sleep -Milliseconds 200
}
if (-not $routeFound) {
    Write-Host '[setup] WARNING: default route not seen after 10s' -ForegroundColor Yellow
}

Write-Phase 'setup' 'Flush IP cache'
netsh interface ip delete destinationcache 2>&1 | Out-Null

Write-Phase 'setup' 'Prefetch'
& curl.exe -fsS --parallel --max-time 10 --write-out '%{stderr}  prefetch %{response_code}: %{url_effective}\n' @AllTestUrls > $null
if ($LASTEXITCODE -ne 0) { Write-Warning 'Prefetch failed' }

Write-Output 'Setup complete.'
Write-Output "  TUN adapter : $($adapter.Name) [$($adapter.InterfaceDescription)] - $($adapter.Status)"
Write-Output "  Tasks: $TaskNameSingbox, $TaskNameGeodata"
exit 0
