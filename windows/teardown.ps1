#Requires -Version 7.0
#Requires -PSEdition Core
#Requires -RunAsAdministrator
. "$PSScriptRoot\common.ps1"
<#
.SYNOPSIS
    Tear down sing-box-extended TUN proxy on Windows.
#>
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Assert-Admin
Write-Phase 'teardown' 'Phase 1: stop and remove Scheduled Tasks'
$tasksToRemove = @($TaskNameGeodata, $TaskNameSingbox)
foreach ($name in $tasksToRemove) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($task) {
        if ($task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
        Unregister-ScheduledTask -InputObject $task -Confirm:$false
        Write-Phase 'teardown' "  removed task $name"
    }
}

Write-Phase 'teardown' 'Phase 2: wait for TUN adapter to disappear'
for ($i = 0; $i -lt 5; $i++) {
    $a = Get-NetAdapter -Name $TunAdapterName -ErrorAction SilentlyContinue
    if (-not $a) { break }
    Start-Sleep -Seconds 1
}

Write-Phase 'teardown' 'Phase 3: verify clean'
$dirty = @()
if (Get-NetAdapter -Name $TunAdapterName -ErrorAction SilentlyContinue) { $dirty += "$TunAdapterName adapter still present" }
foreach ($name in $tasksToRemove) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        $dirty += "Scheduled Task $name still registered"
    }
}

try {
    Clear-DnsClientCache -ErrorAction Stop
} catch {
    $dirty += "could not flush the Windows DNS cache: $($_.Exception.Message)"
}

if ($dirty.Count -eq 0) {
    Write-Output 'Teardown complete. System clean.'
    exit 0
}
Write-Host '[teardown] Teardown incomplete:' -ForegroundColor Red
foreach ($d in $dirty) { Write-Host "  - $d" -ForegroundColor Red }
exit 1
