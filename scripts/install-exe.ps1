# IvyeaOps Windows x64 免 Python 安装器
#
# 用于 GitHub Release 的 IvyeaOps-Windows-x64.zip：
#   1. 不安装 Python / Node
#   2. 启动器首次运行时生成密钥和管理员密码哈希
#   3. 创建桌面快捷方式（常驻控制窗口，关闭窗口即停止服务）
#   4. 自动启动控制窗口并打开浏览器

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$ExistingData = Join-Path $RepoRoot "data"
if ($env:IVYEA_OPS_DATA_DIR -or $env:IVYEA_OPS_ROOT -or
    (Test-Path -LiteralPath (Join-Path $RepoRoot "server\.env")) -or
    ((Test-Path -LiteralPath $ExistingData) -and
     ((Get-Item -Force -LiteralPath $ExistingData).Attributes -band [IO.FileAttributes]::ReparsePoint -or
      @(Get-ChildItem -LiteralPath $ExistingData -Force).Count))) {
    throw "Existing installation. In-place upgrades are blocked. See docs/UPGRADE.md."
}
$Generation = Join-Path $RepoRoot "docs\data-generation.txt"
if (!(Test-Path -LiteralPath $Generation -PathType Leaf) -or
    ((Get-Content -LiteralPath $Generation -Raw).Trim() -cne "ivyea-generation-v3")) {
    throw "Missing data generation protocol."
}
Set-Location $RepoRoot

function Write-Info($msg) { Write-Host "[IvyeaOps] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[IvyeaOps] 注意: $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "[IvyeaOps] 错误: $msg" -ForegroundColor Red; Read-Host "按回车退出"; exit 1 }
function Get-DesktopCandidates {
    $Candidates = @()
    try { $Candidates += [Environment]::GetFolderPath("Desktop") } catch {}
    try { $Candidates += (New-Object -ComObject WScript.Shell).SpecialFolders.Item("Desktop") } catch {}
    if ($env:OneDrive) { $Candidates += (Join-Path $env:OneDrive "Desktop") }
    if ($env:PUBLIC) { $Candidates += (Join-Path $env:PUBLIC "Desktop") }
    return $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique
}
$ServerExe = "$RepoRoot\IvyeaOpsServer.exe"
$Launcher = $ServerExe
$Stopper = "$RepoRoot\停止 IvyeaOps.bat"
$EnvFile = "$RepoRoot\server\.env"
$DataDir = "$RepoRoot\data"
if (-not (Test-Path $ServerExe)) { Write-Fail "未找到 IvyeaOpsServer.exe。请确认下载的是 IvyeaOps-Windows-x64.zip。" }
if (-not (Test-Path "$RepoRoot\client\dist\index.html")) { Write-Fail "未找到 client\dist\index.html，发行包不完整。" }
if (-not (Test-Path "$RepoRoot\server")) { New-Item -ItemType Directory -Path "$RepoRoot\server" | Out-Null }
if (-not (Test-Path $DataDir)) { New-Item -ItemType Directory -Path $DataDir | Out-Null }

try {
    $Desktop = @(Get-DesktopCandidates | Select-Object -First 1)[0]
    if (-not $Desktop) { throw "未找到桌面路径" }
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut("$Desktop\IvyeaOps.lnk")
    $Shortcut.TargetPath = $Launcher
    $Shortcut.WorkingDirectory = $RepoRoot
    $Shortcut.Description = "启动 IvyeaOps 工作台（关闭窗口即停止服务）"
    $ShortcutIcon = "$RepoRoot\client\public\favicon.ico"
    if (Test-Path $ShortcutIcon) { $Shortcut.IconLocation = $ShortcutIcon }
    $Shortcut.Save()
    Write-Info "  桌面快捷方式已创建：IvyeaOps"
} catch {
    Write-Warn "桌面快捷方式创建失败（不影响使用），可手动双击 IvyeaOpsServer.exe。"
}

Write-Host ""
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host "  IvyeaOps Windows x64 安装完成！" -ForegroundColor Green
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host ""
Write-Host "  以后双击桌面「IvyeaOps」会打开控制窗口；关闭窗口即停止服务。"
Write-Host "  首次启动请记下本机窗口中的临时密码。"
Write-Host "  「停止 IvyeaOps.bat」仍作为备用停止入口。"
Write-Host "  如需排错，看 logs\ivyeaops.err.log / logs\ivyeaops.out.log。"
Write-Host ""
Write-Info "正在启动控制窗口并打开浏览器..."
Start-Process -FilePath $Launcher
