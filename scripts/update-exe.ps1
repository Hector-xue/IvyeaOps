# IvyeaOps Windows x64 one-click updater.
#
# Only for an unused empty package without configuration. See docs/UPGRADE.md:
#   1. download the update
#   2. validate protocol, then stop only this installation
#   3. copy new program files over the current folder
#   4. keep user data/config: data\, logs\, server\.env
#   5. restart IvyeaOpsServer.exe

param(
    [string]$DownloadUrl = "https://github.com/Hector-xue/IvyeaOps/releases/latest/download/IvyeaOps-Windows-x64.zip",
    # Pre-downloaded bundle (the in-app updater downloads with live progress and
    # hands the file here) -- skips the Invoke-WebRequest step entirely.
    [string]$ZipPath = "",
    [switch]$NonInteractive
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Capture the param before the script reuses $ZipPath as its temp-file variable
# further down (otherwise the param value would be clobbered).
$ZipPathParam = ""
if ($ZipPath -and (Test-Path $ZipPath)) { $ZipPathParam = (Resolve-Path $ZipPath).Path }

$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$ExistingData = Join-Path $RepoRoot "data"
if ($env:IVYEA_OPS_DATA_DIR -or $env:IVYEA_OPS_ROOT -or
    (Test-Path -LiteralPath (Join-Path $RepoRoot "server\.env")) -or
    ((Test-Path -LiteralPath $ExistingData) -and
     ((Get-Item -Force -LiteralPath $ExistingData).Attributes -band [IO.FileAttributes]::ReparsePoint -or
      @(Get-ChildItem -LiteralPath $ExistingData -Force).Count))) {
    throw "Existing installation. In-place upgrades are blocked. See docs/UPGRADE.md."
}
Set-Location $RepoRoot

# Always record the run to logs\update.log. The updater often runs hidden (from
# the .bat / in-app button), so without this a failure leaves no trace and is
# impossible to diagnose. Best-effort: never let logging break the update.
try {
    $LogDir = Join-Path $RepoRoot "logs"
    if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Force -Path $LogDir | Out-Null }
    Start-Transcript -Path (Join-Path $LogDir "update.log") -Append -Force | Out-Null
} catch {}

function Write-Info($msg) { Write-Host "[IvyeaOps] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[IvyeaOps] WARN: $msg" -ForegroundColor Yellow }
function Write-Fail($msg) {
    Write-Host "[IvyeaOps] ERROR: $msg" -ForegroundColor Red
    if (-not $NonInteractive -and $env:IVYEAOPS_NONINTERACTIVE -ne "1") {
        Read-Host "Press Enter to exit"
    }
    exit 1
}

function Find-PackageRoot($ExtractDir) {
    $directExe = Join-Path $ExtractDir "IvyeaOpsServer.exe"
    if (Test-Path $directExe) { return $ExtractDir }

    $dirs = Get-ChildItem $ExtractDir -Directory
    foreach ($d in $dirs) {
        if (Test-Path (Join-Path $d.FullName "IvyeaOpsServer.exe")) { return $d.FullName }
    }
    return $null
}

Write-Host ""
Write-Host "=======================================================" -ForegroundColor Green
Write-Host "  IvyeaOps Windows x64 updater" -ForegroundColor Green
Write-Host "=======================================================" -ForegroundColor Green
Write-Host ""
Write-Host "  Keeps:   data\, logs\, server\.env"
Write-Host "  Updates: program files, frontend, scripts, docs"
Write-Host ""

$EnvFile = Join-Path $RepoRoot "server\.env"
$DataDir = Join-Path $RepoRoot "data"
if (-not (Test-Path $DataDir)) { New-Item -ItemType Directory -Force -Path $DataDir | Out-Null }

$TempRoot = Join-Path $env:TEMP ("IvyeaOpsUpdate-" + [Guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempRoot "IvyeaOps-Windows-x64.zip"
$ExtractDir = Join-Path $TempRoot "extract"
$EnvBackup = Join-Path $TempRoot "server.env.backup"

try {
    New-Item -ItemType Directory -Force -Path $TempRoot, $ExtractDir | Out-Null
    if (Test-Path $EnvFile) { Copy-Item $EnvFile $EnvBackup -Force }

    if ($ZipPathParam) {
        Write-Info "Using pre-downloaded package: $ZipPathParam"
        Copy-Item $ZipPathParam $ZipPath -Force
    } else {
        Write-Info "Downloading latest Windows x64 package..."
        Invoke-WebRequest -Uri $DownloadUrl -OutFile $ZipPath -UseBasicParsing
    }

    Write-Info "Extracting update package..."
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractDir -Force
    $PackageRoot = Find-PackageRoot $ExtractDir
    if (-not $PackageRoot) { Write-Fail "Invalid update package: IvyeaOpsServer.exe not found." }

    $capability = Join-Path $PackageRoot "docs\history-writer.txt"
    if (!(Test-Path -LiteralPath $capability -PathType Leaf) -or
        ((Get-Content -LiteralPath $capability -Raw).Trim() -cne "ivyea-history-v2")) {
        Write-Fail "History protocol incompatible. Keep this installation and data unchanged."
    }
    $gen = Join-Path $PackageRoot "docs\data-generation.txt"
    if (!(Test-Path -LiteralPath $gen -PathType Leaf) -or
        ((Get-Content -LiteralPath $gen -Raw).Trim() -cne "ivyea-generation-v3")) {
        Write-Fail "Data generation protocol missing. Installation unchanged."
    }
    # Only stop this installation's server and agent. A shared image name or
    # listening port is not evidence that a process belongs to this installation.
    $ServerExePath = Join-Path $RepoRoot "IvyeaOpsServer.exe"
    $servers = @(Get-Process -Name IvyeaOpsServer -ErrorAction SilentlyContinue)
    foreach ($proc in $servers) {
        if (!$proc.Path) { Write-Fail "Unable to verify a server process. Check all writers first." }
        if ($proc.Path -eq $ServerExePath) {
            $proc.Kill()
            if (!$proc.WaitForExit(15000)) { Write-Fail "Server still running. Update stopped." }
        }
    }
    $remaining = @(Get-Process -Name IvyeaOpsServer -ErrorAction SilentlyContinue |
        Where-Object { !$_.Path -or $_.Path -eq $ServerExePath })
    if ($remaining.Count) { Write-Fail "Server restarted. Stop its supervisor before updating." }
    if (Test-Path -LiteralPath $ServerExePath) {
        $fs = [System.IO.File]::Open($ServerExePath, 'Open', 'ReadWrite', 'None')
        $fs.Close()
    }

    Write-Info "Copying program files while keeping data and config..."
    $robocopyArgs = @(
        $PackageRoot,
        $RepoRoot,
        "/E",
        "/XD", "data", "logs", ".git",
        "/XF", ".env",
        "/R:2",
        "/W:1",
        "/NFL",
        "/NDL",
        "/NP"
    )
    if ((Test-Path -LiteralPath $EnvFile) -or
        ((Get-Item -Force -LiteralPath $DataDir).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        @(Get-ChildItem -Force -LiteralPath $DataDir).Count) {
        Write-Fail "Data or configuration appeared during update. Keep the current directory."
    }
    & robocopy @robocopyArgs | Out-Host
    $rc = $LASTEXITCODE
    if ($rc -gt 7) { Write-Fail "File copy failed, robocopy exit code: $rc" }

    if ((Test-Path $EnvBackup) -and -not (Test-Path $EnvFile)) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $EnvFile) | Out-Null
        Copy-Item $EnvBackup $EnvFile -Force
    }

    $ServerExe = Join-Path $RepoRoot "IvyeaOpsServer.exe"
    if (-not (Test-Path $ServerExe)) { Write-Fail "IvyeaOpsServer.exe not found after update." }

    Write-Info "Starting IvyeaOps..."
    Start-Process -FilePath $ServerExe -WorkingDirectory $RepoRoot | Out-Null
    Write-Host ""
    Write-Info "Update complete. Data and config were preserved."
} catch {
    Write-Fail $_
} finally {
    try { Remove-Item -Recurse -Force $TempRoot -ErrorAction SilentlyContinue } catch {}

    try { Stop-Transcript | Out-Null } catch {}
}
