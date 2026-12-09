#Requires -Version 7.0
#Requires -PSEdition Core
. "$PSScriptRoot\common.ps1"

$configInput = if (Test-Path -LiteralPath $SingboxConfig -PathType Leaf) { $SingboxConfig } else { '-n' }
& jq -er --argjson summary true -f (Join-Path $RepoRoot 'shared/config_status.jq') $configInput
if ($LASTEXITCODE -ne 0) { throw 'Cannot read proxy status.' }

$tasks   = Get-ScheduledTask -TaskName $TaskNameSingbox, $TaskNameGeodata -ErrorAction SilentlyContinue
$procs   = Get-Process -Name 'sing-box' -ErrorAction SilentlyContinue
$adapter = Get-NetAdapter -Name $TunAdapterName -ErrorAction SilentlyContinue

if ($tasks)   { $tasks   | Select-Object TaskName, State                    | Format-Table -AutoSize }
if ($procs)   { $procs   | Select-Object Name, Id, CPU                      | Format-Table -AutoSize }
if ($adapter) { $adapter | Select-Object Name, InterfaceDescription, Status | Format-Table -AutoSize }
if (-not $tasks -and -not $procs -and -not $adapter) { Write-Host 'Not running.' }
