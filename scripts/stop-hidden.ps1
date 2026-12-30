# Stop only a verified executable belonging to this installation.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Server = Join-Path $RepoRoot "IvyeaOpsServer.exe"
$Selection = Join-Path $RepoRoot ".ivyea-active.json"
if (Test-Path -LiteralPath $Selection) {
    $Slot = (Get-Content -Raw -LiteralPath $Selection | ConvertFrom-Json).slot
    if ($Slot -cnotmatch '^v[0-9]+[.][0-9]+[.][0-9]+-[a-z0-9_]{8,32}$') { throw "Invalid program slot" }
    $Server = Join-Path (Join-Path (Join-Path $RepoRoot ".ivyea-programs") $Slot) "IvyeaOpsServer.exe"
}
$Python = Join-Path $RepoRoot "server\.venv\Scripts\python.exe"
$PidFile = Join-Path $RepoRoot "data\ivyeaops.pid"
$Targets = @(Get-Process -Name IvyeaOpsServer -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path -eq $Server })
if (Test-Path -LiteralPath $PidFile) {
    $Number = [int](Get-Content -LiteralPath $PidFile -Raw)
    $Item = Get-Process -Id $Number -ErrorAction SilentlyContinue
    if ($Item -and $Item.Path -eq $Python) {
        $Meta = Get-CimInstance Win32_Process -Filter "ProcessId=$Number"
        if ($Meta.CommandLine -match '\s-m\s+(ivyeaops_asgi|uvicorn\s+(ivyeaops_asgi|app\.main):app)\s') {
            $Targets += $Item
        }
    }
}
if (!$Targets.Count) { throw "No verified process for this installation. Check the process path and supervisor." }
foreach ($Item in $Targets) {
    if ($Item.HasExited) { continue }
    $Item.Kill()
    if (!$Item.WaitForExit(15000)) { throw "Still running" }
}
if (Get-Process -Name IvyeaOpsServer -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $Server }) {
    throw "Server restarted. Stop the supervisor."
}
Write-Host "Verified processes stopped. Check other workers before upgrading."
