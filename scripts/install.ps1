# IvyeaOps 一键安装（Windows / PowerShell 5.1+）
#
# 做的事：
#   1. 自动检测 Python 3.9+ 和源码构建所需的 Node；缺失则用 winget 自动安装
#   2. 创建独立虚拟环境 server\.venv 并安装后端依赖
#   3. 构建前端
#   4. 生成 server\.env（随机密钥 + 管理员密码哈希；密码留空则自动生成并显示）
#   5. 创建桌面快捷方式（默认后台启动，不常驻终端窗口）
#   6. 可选：立即启动
#
# 用法：双击根目录的「安装 IvyeaOps.bat」，或：
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1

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
if ((Test-Path -LiteralPath (Join-Path $RepoRoot "VERSION")) -and
    (!(Test-Path -LiteralPath $Generation -PathType Leaf) -or
     ((Get-Content -LiteralPath $Generation -Raw).Trim() -cne "ivyea-generation-v3"))) {
    throw "Missing data generation protocol."
}
Set-Location -LiteralPath $RepoRoot

function Write-Info($msg) { Write-Host "[IvyeaOps] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[IvyeaOps] 注意: $msg" -ForegroundColor Yellow }
function Write-Fail($msg) { Write-Host "[IvyeaOps] 错误: $msg" -ForegroundColor Red; Read-Host "按回车退出"; exit 1 }

function Test-Cmd($name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

function Refresh-Path {
    # 把机器/用户 PATH 重新读进当前会话，让刚装好的工具立即可见。
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = ($machine, $user -join ";")
}

function Find-Python {
    foreach ($bin in @("python", "python3", "py")) {
        if (-not (Test-Cmd $bin)) { continue }
        try {
            $ver = & $bin --version 2>&1
            if ($ver -match "Python (\d+)\.(\d+)") {
                if ([int]$Matches[1] -gt 3 -or ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 9)) { return $bin }
            }
        } catch {}
    }
    return $null
}

function Find-Node {
    if (-not (Test-Cmd "node")) { return $false }
    try {
        $v = & node --version 2>$null
        if ($LASTEXITCODE -eq 0 -and $v -is [string] -and $v -match '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
            $major = [int]$Matches[1]
            $minor = [int]$Matches[2]
            if (-not ($major -ge 22 -or ($major -eq 20 -and $minor -ge 19))) { return $false }
            if (-not (Test-Cmd "npm")) { return $false }
            $npmVersion = & npm --version 2>$null
            return ($LASTEXITCODE -eq 0 -and $npmVersion -is [string] -and $npmVersion -match '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')
        }
    } catch {}
    return $false
}

# npm ci 清空 node_modules，构建会清理 dist。先检查父目录，避免跟随链接和 junction。
function Assert-LocalClientPaths {
    foreach ($relative in @("client", "client\node_modules", "client\dist", "client\dist\assets", "client\dist\index.html")) {
        $path = Join-Path $RepoRoot $relative
        try {
            $attributes = [System.IO.File]::GetAttributes($path)
        } catch [System.IO.FileNotFoundException], [System.IO.DirectoryNotFoundException] {
            continue
        }
        if ($attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "拒绝写入重解析点 $relative。请使用独立工作副本和本地目录，保留共享目标。"
        }
    }
}
Assert-LocalClientPaths

# 预构建发行包已自带 client\dist —— 此时完全不需要 Node/npm 与前端构建。
$HasPrebuilt = (-not (Test-Path -LiteralPath "$RepoRoot\.git")) -and (Test-Path -LiteralPath "$RepoRoot\client\dist\index.html" -PathType Leaf)

# ── 1. 自动检测 / 安装运行环境 ────────────────────────────────────────────────
Write-Info "检测运行环境..."
if ($HasPrebuilt) { Write-Info "  检测到预构建前端 dist —— 将跳过 Node 安装与前端构建。" }
$HasWinget = Test-Cmd "winget"

$Python = Find-Python
if (-not $Python) {
    if ($HasWinget) {
        Write-Warn "未检测到 Python 3.9+，正在用 winget 自动安装（约 1-2 分钟）..."
        winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
        Refresh-Path
        $Python = Find-Python
    }
    if (-not $Python) {
        Write-Fail "需要 Python 3.9+。请从 https://www.python.org/ 安装（勾选 Add to PATH），重开终端后重试。"
    }
}

if (-not $HasPrebuilt -and -not (Find-Node)) {
    if ($HasWinget -and -not (Test-Cmd "node")) {
        Write-Warn "未检测到 Node.js，正在用 winget 自动安装（约 1-2 分钟）..."
        winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements
        Refresh-Path
    }
    if (-not (Find-Node)) {
        Write-Fail "源码构建需要 Node.js 20.19 以上的 20.x 或 22 及以上版本和 npm，建议使用维护中的 LTS。请从 https://nodejs.org/ 安装，重开终端后重试。"
    }
}

Write-Info "  Python: $(& $Python --version)"
if (-not $HasPrebuilt) { Write-Info "  Node:   $(& node --version)" }

# ── 1.5 国内镜像自动检测 ──────────────────────────────────────────────────────
# pip / npm 从中国大陆很慢。若 google 不可达则判定为大陆网络，pip/npm 走清华
# + 淘宝镜像。覆盖：环境变量 IVYEA_CN=1（强制开）/ IVYEA_CN=0（强制关）。
$PipMirror = @(); $NpmMirror = @()
$useCN = $false
if ($env:IVYEA_CN -eq "1") { $useCN = $true }
elseif ($env:IVYEA_CN -eq "0") { $useCN = $false }
else {
    try { Invoke-WebRequest -Uri "https://www.google.com" -TimeoutSec 4 -UseBasicParsing -ErrorAction Stop | Out-Null }
    catch { $useCN = $true }
}
if ($useCN) {
    Write-Info "检测到国内网络 —— 启用清华 PyPI + 淘宝 npm 镜像加速（设 IVYEA_CN=0 可关闭）"
    $PipMirror = @("-i", "https://pypi.tuna.tsinghua.edu.cn/simple")
    $env:PIP_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
    $NpmMirror = @("--registry=https://registry.npmmirror.com")
    $env:npm_config_registry = "https://registry.npmmirror.com"
    # uv (used by the optional Hermes installer) honours these.
    $env:UV_DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
    $env:UV_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"
}

# ── 2. 后端依赖（独立虚拟环境）────────────────────────────────────────────────
Write-Info "创建虚拟环境并安装后端依赖..."
$VenvPy = "$RepoRoot\server\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    & $Python -m venv "$RepoRoot\server\.venv"
}
if (-not (Test-Path $VenvPy)) { Write-Fail "创建虚拟环境失败。" }

$Wheelhouse = "$RepoRoot\server\vendor\wheels"
$HasWheelhouse = (Test-Path $Wheelhouse) -and [bool](Get-ChildItem -Path $Wheelhouse -Filter "*.whl" -ErrorAction SilentlyContinue | Select-Object -First 1)
$PyTag = & $VenvPy -c "import sys; print(f'cp{sys.version_info.major}{sys.version_info.minor}')"
$WheelPlatform = & $VenvPy -IB -c "import sysconfig; print(sysconfig.get_platform())"
$Locked = $PyTag -eq "cp312" -and $WheelPlatform -eq "win-amd64"
if ($Locked) {
    $Feed = @()
    if ($HasWheelhouse) {
        Write-Info "  使用预置 Windows x64 依赖包和哈希锁。"
        $Feed = @("--no-index", "--find-links", $Wheelhouse)
    } else {
        $Feed = $PipMirror
    }
    & $VenvPy -m pip install -q @Feed --only-binary=:all: --require-hashes -r "$RepoRoot\server\locks\windows-312.txt"
    if ($LASTEXITCODE -ne 0) { Write-Fail "依赖锁或安装包校验失败，已停止安装。" }
    & $VenvPy -m pip install -q --no-index -r "$RepoRoot\server\requirements.txt"
} else {
    if ($HasWheelhouse) { Write-Warn "预置依赖包面向 Windows x64 Python 3.12，当前为 $PyTag $WheelPlatform，将在线安装后端依赖。" }
    & $VenvPy -m pip install -q @PipMirror --upgrade pip
    & $VenvPy -m pip install -q @PipMirror -r "$RepoRoot\server\requirements.txt"
}
if ($LASTEXITCODE -ne 0) { Write-Fail "后端依赖安装失败。请检查网络、Python 版本或磁盘空间后重试。" }
& $VenvPy -IB "$RepoRoot\server\app\core\browser_driver.py"
if ($LASTEXITCODE -ne 0) { Write-Fail "随包网页登录驱动启动失败。" }
Write-Info "  后端依赖已装进 server\.venv。"
# 工作台独立登录窗口优先用系统浏览器。仅在找不到 Edge 和 Chrome 时随安装准备。
& $VenvPy -c "import sys; sys.path.insert(0, sys.argv[1]); from app.core.browser_path import _browser_bin; sys.exit(0 if _browser_bin() else 1)" "$RepoRoot\server"
if ($LASTEXITCODE -ne 0) {
    & $VenvPy -m playwright install --no-shell chromium
    if ($LASTEXITCODE -ne 0) { Write-Warn "未能准备网页登录浏览器，接口授权仍可使用。" }
}

# ── 3. 前端构建（预构建包已自带 dist 则整段跳过）──────────────────────────────
if (-not $HasPrebuilt) {
Write-Info "构建前端..."
Set-Location -LiteralPath "$RepoRoot\client"
# 关键修复：
#  · 不要 --silent —— 它会吞掉 npm 的安装/构建错误，正是“看起来装好了其实没构建”的根因。
#  · NODE_ENV=development —— 确保安装 devDependencies（vite/tsc）。不用 --include=dev flag：
#    该 flag 在部分 npm 版本上会触发 "Exit handler never called!" 崩溃（崩却假装成功、
#    留下残缺 node_modules）；用环境变量等效且更稳。
#  · 逐步检查退出码 + 最后校验 dist\index.html，绝不再谎报成功。
$env:NODE_ENV = "development"
Assert-LocalClientPaths
& npm ci --no-audit --no-fund @NpmMirror
if ($LASTEXITCODE -ne 0) { Set-Location -LiteralPath $RepoRoot; Write-Fail "前端依赖安装失败（npm ci）。常见：npm 镜像/网络不通、磁盘空间不足。修复后重跑安装。" }
Assert-LocalClientPaths
& npm run build
if ($LASTEXITCODE -ne 0) { Set-Location -LiteralPath $RepoRoot; Write-Fail "前端构建失败。若提示 'tsc/vite 不是内部或外部命令'，多为 devDependencies 未装全。请检查依赖安装日志后重试安装脚本" }
if (-not (Test-Path -LiteralPath "$RepoRoot\client\dist\index.html" -PathType Leaf)) { Set-Location -LiteralPath $RepoRoot; Write-Fail "前端构建未产出 client\dist\index.html —— 详见上方报错。控制台首页会因此 404。" }
Set-Location -LiteralPath $RepoRoot
Write-Info "  前端已构建到 client\dist。"
} else {
    Write-Info "  使用预构建前端 client\dist（已跳过 Node 与前端构建）。"
}

# ── 4. 生成 server\.env ───────────────────────────────────────────────────────
$EnvFile = "$RepoRoot\server\.env"
if (Test-Path $EnvFile) {
    Write-Warn ".env 已存在 — 跳过生成（如需重置请删除后重跑）。"
} else {
    Write-Info "生成 server\.env..."
    $Secret = & $VenvPy -c "import secrets; print(secrets.token_urlsafe(32))"

    Write-Host ""
    Write-Host "  设置网页管理员密码（直接回车 = 自动随机生成并显示）。"
    $SecurePw = Read-Host "  管理员密码" -AsSecureString
    $Pw = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecurePw))
    $Generated = $false
    if ([string]::IsNullOrWhiteSpace($Pw)) {
        $Pw = & $VenvPy -c "import secrets; print(secrets.token_urlsafe(9))"
        $Generated = $true
    }
    $PwBytes = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Pw))
    $PwHash = $PwBytes | & $VenvPy -c "import base64,bcrypt,sys; print(bcrypt.hashpw(base64.b64decode(sys.stdin.read()), bcrypt.gensalt()).decode())"
    if ($LASTEXITCODE -ne 0 -or !$PwHash) { Write-Fail "Password setup failed" }

    @"
# 由 scripts\install.ps1 生成，可按需修改。完整说明见 docs\CONFIG.md。

IVYEA_OPS_HOST=127.0.0.1
IVYEA_OPS_PORT=8001
IVYEA_OPS_DEV=0

# 会话签名密钥（保密，设好后不要改，否则所有人退出登录）
IVYEA_OPS_SECRET=$Secret

IVYEA_OPS_USER=admin
IVYEA_OPS_PASSWORD_HASH=$PwHash

IVYEA_OPS_ALLOWED_ORIGINS=http://127.0.0.1:8001
"@ | Out-File -FilePath $EnvFile -Encoding utf8
    Write-Info "  server\.env 已创建。"
    if ($Generated) {
        Write-Host ""
        Write-Host "  ★ 已自动生成管理员密码：$Pw" -ForegroundColor Yellow
        Write-Host "    用户名 admin，请记下来；可在网页「系统配置 → 账号安全」里修改。" -ForegroundColor Yellow
    }
}

if (-not (Test-Path "$RepoRoot\data")) { New-Item -ItemType Directory -Path "$RepoRoot\data" | Out-Null }

# ── 4.5 内置 IvyeaAgent ─────────────────────────────────────────────────────
# 新部署默认使用 IvyeaAgent 承担 Agent、知识库与本地检索；Hermes/Ollama
# 只作为旧部署兼容组件，需要显式设置 IVYEA_OPS_INSTALL_LEGACY_AI=1 才安装。
Write-Host ""
Write-Info "安装内置 IvyeaAgent（Agent + 知识库 + 本地检索）..."
try {
    $VenvScripts = Split-Path -Parent $VenvPy
    $IvyeaBin = Join-Path $VenvScripts "ivyea.exe"
    $IvyeaAgentSource = $env:IVYEA_AGENT_LOCAL
    $IvyeaAgentRef = $env:IVYEA_AGENT_REF
    $BundledAgent = Join-Path $RepoRoot "agent"
    if ($IvyeaAgentSource -and !(Test-Path -LiteralPath (Join-Path $IvyeaAgentSource "pyproject.toml"))) {
        throw "Incomplete local IvyeaAgent."
    }
    if (!(Test-Path $IvyeaBin) -or $IvyeaAgentSource -or $IvyeaAgentRef -or (Test-Path (Join-Path $BundledAgent "pyproject.toml"))) {
        if ([string]::IsNullOrWhiteSpace($IvyeaAgentSource) -and (Test-Path (Join-Path $BundledAgent "pyproject.toml"))) {
            $IvyeaAgentSource = $BundledAgent
        }
        $SiblingAgent = Join-Path (Split-Path -Parent $RepoRoot) "ivyea-agent"
        if ([string]::IsNullOrWhiteSpace($IvyeaAgentSource) -and !$IvyeaAgentRef -and (Test-Path $SiblingAgent)) {
            $IvyeaAgentSource = (Resolve-Path $SiblingAgent).Path
        }
        if (-not [string]::IsNullOrWhiteSpace($IvyeaAgentSource) -and (Test-Path $IvyeaAgentSource)) {
            Write-Info "  从本地源码安装 IvyeaAgent：$IvyeaAgentSource"
            & $VenvPy -m pip install -q @PipMirror -e $IvyeaAgentSource
        } else {
            $IvyeaAgentRepo = if ($env:IVYEA_AGENT_REPO) { $env:IVYEA_AGENT_REPO } else { "https://github.com/Hector-xue/ivyea-agent.git" }
            $IvyeaAgentRef = $env:IVYEA_AGENT_REF
            if ([string]::IsNullOrWhiteSpace($IvyeaAgentRef)) {
                try {
                    $rel = Invoke-RestMethod -TimeoutSec 8 -Headers @{ "User-Agent" = "IvyeaOps" } `
                        -Uri "https://api.github.com/repos/Hector-xue/ivyea-agent/releases/latest"
                    $IvyeaAgentRef = $rel.tag_name
                } catch { $IvyeaAgentRef = $null }
                if ($IvyeaAgentRef -cnotmatch '^v[0-9]+\.[0-9]+\.[0-9]+$') {
                    throw "Cannot verify IvyeaAgent release. Set IVYEA_AGENT_REF or IVYEA_AGENT_LOCAL."
                }
            }
            Write-Info "  从 Git 安装 IvyeaAgent：$IvyeaAgentRef"
            & $VenvPy -m pip install -q @PipMirror "git+$IvyeaAgentRepo@$IvyeaAgentRef"
        }
    }
    if ($LASTEXITCODE -ne 0) { throw "IvyeaAgent pip install failed." }
    if ($IvyeaAgentSource) {
        & $VenvPy -IB -c "import ivyea_agent,sys,pathlib;sys.exit(pathlib.Path(ivyea_agent.__file__).resolve().parent!=(pathlib.Path(sys.argv[1])/'ivyea_agent').resolve())" $IvyeaAgentSource
        if ($LASTEXITCODE -ne 0) { throw "Installed Agent source mismatch." }
    } elseif ($IvyeaAgentRef -cmatch '^v[0-9]+\.[0-9]+\.[0-9]+ }
    if ($Locked) {
        & $VenvPy -m pip install -q --dry-run --no-index --require-hashes -r "$RepoRoot\server\locks\windows-312.txt"
        if ($LASTEXITCODE -ne 0) { Write-Fail "安装 Agent 后依赖偏离 Windows 锁。" }
    }
    $UserHome = if ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath("UserProfile") }
    $IvyeaHome = Join-Path $UserHome ".ivyea"
    New-Item -ItemType Directory -Force -Path (Join-Path $IvyeaHome "knowledge") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $IvyeaHome "models") | Out-Null
    if ((Test-Path $IvyeaBin) -and $env:IVYEA_AGENT_AUTO_START -ne '0') {
        & $IvyeaBin self doctor
        try { & $IvyeaBin retrieval sync --json | Out-Null } catch {}
        try { & $IvyeaBin self service-start --host 127.0.0.1 --port 8765 | Out-Host } catch {
            Write-Warn "IvyeaAgent 服务暂未启动；打开 IvyeaOps 后会自动重试拉起。"
        }
        Write-Info "  IvyeaAgent 已就绪：$IvyeaBin"
    } else {
        if (!(Test-Path $IvyeaBin)) { throw "Agent executable not installed." }
        Write-Info "已跳过自动启动与同步。"
    }
} catch {
    Write-Fail "IvyeaAgent 安装未完成，请检查安装源或指定 IVYEA_AGENT_LOCAL。$_"
}

if ($env:IVYEA_OPS_INSTALL_LEGACY_AI -eq "1") {
    try {
        & powershell -NoProfile -ExecutionPolicy Bypass -File "$RepoRoot\scripts\install-components.ps1" -Component legacy
    } catch {
        Write-Warn "旧兼容组件 Hermes 安装失败（不影响 IvyeaOps 主程序）：$_"
        Write-Warn "稍后可运行：powershell -ExecutionPolicy Bypass -File scripts\install-components.ps1 -Component legacy"
    }
    Write-Host "  旧链路安装路径会被 IvyeaOps 自动发现；如未识别，可在「系统配置 → 智能体」里填路径。" -ForegroundColor Yellow
}

# ── 5. 桌面快捷方式（默认后台启动，不常驻终端窗口）──────────────────────────────
$Launcher = "$RepoRoot\启动 IvyeaOps (后台).vbs"
$DebugLauncher = "$RepoRoot\启动 IvyeaOps.bat"
if (-not (Test-Path $Launcher)) {
    Write-Warn "未找到「启动 IvyeaOps (后台).vbs」，将退回使用可见窗口启动器。"
    $Launcher = $DebugLauncher
}
if (-not (Test-Path $Launcher)) {
    Write-Warn "未找到启动器，跳过快捷方式创建。"
}
if (Test-Path $Launcher) {
try {
    $Desktop = [Environment]::GetFolderPath("Desktop")
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut("$Desktop\IvyeaOps.lnk")
    $Shortcut.TargetPath = $Launcher
    $Shortcut.WorkingDirectory = $RepoRoot
    $Shortcut.Description = "启动 IvyeaOps 工作台"
    $ShortcutIcon = "$RepoRoot\client\public\favicon.ico"  # 圆角多尺寸 ICO，用于 Windows 桌面快捷方式
    if (Test-Path $ShortcutIcon) {
        $Shortcut.IconLocation = $ShortcutIcon
    }
    $Shortcut.Save()
    Write-Info "  桌面快捷方式已创建：IvyeaOps"
} catch {
    Write-Warn "桌面快捷方式创建失败（不影响使用），可手动双击「启动 IvyeaOps.bat」。"
}
}

# ── 6. 完成 / 可选立即启动 ────────────────────────────────────────────────────
Write-Host ""
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host "  IvyeaOps 安装完成！" -ForegroundColor Green
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host ""
Write-Host "  以后双击桌面「IvyeaOps」即可后台启动，不会常驻终端窗口。"
Write-Host "  需要停止后台服务时，双击「停止 IvyeaOps.bat」。"
Write-Host "  如果需要查看启动日志/排错，可双击「启动 IvyeaOps.bat」（可见窗口模式）。"
Write-Host "  想让同一局域网（同 Wi-Fi/路由器）下的其他电脑、手机也能用？"
Write-Host "    双击「启动 IvyeaOps (局域网共享).bat」——它会自动探测本机 IP、放行防火墙，"
Write-Host "    并在窗口里显示让别人访问的网址，对方浏览器打开即可，无需安装任何东西。" -ForegroundColor Yellow
Write-Host "  首次登录后会有向导，按提示连上 AI 模型即可用全部 AI 功能。"
Write-Host "  注意：Windows 上终端(PTY)板块不可用，其余功能均正常。"
Write-Host ""
$go = Read-Host "现在就启动吗？(Y/n)"
if ($go -ne "n" -and $go -ne "N") {
    Start-Process -FilePath $Launcher
}
) {
        & $VenvPy -IB -c "import ivyea_agent,sys,importlib.metadata as md;sys.exit(not ('v'+ivyea_agent.__version__=='v'+md.version('ivyea-agent')==sys.argv[1]))" $IvyeaAgentRef
        if ($LASTEXITCODE -ne 0) { throw "Installed Agent tag mismatch." }
    }
    & $VenvPy -m pip check
    if ($LASTEXITCODE -ne 0) { Write-Fail "安装组件依赖存在冲突。" }
    if ($Locked) {
        & $VenvPy -m pip install -q --dry-run --no-index --require-hashes -r "$RepoRoot\server\locks\windows-312.txt"
        if ($LASTEXITCODE -ne 0) { Write-Fail "安装 Agent 后依赖偏离 Windows 锁。" }
    }
    $UserHome = if ($env:USERPROFILE) { $env:USERPROFILE } else { [Environment]::GetFolderPath("UserProfile") }
    $IvyeaHome = Join-Path $UserHome ".ivyea"
    New-Item -ItemType Directory -Force -Path (Join-Path $IvyeaHome "knowledge") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $IvyeaHome "models") | Out-Null
    if (Test-Path $IvyeaBin) {
        & $IvyeaBin self doctor
        try { & $IvyeaBin retrieval sync --json | Out-Null } catch {}
        try { & $IvyeaBin self service-start --host 127.0.0.1 --port 8765 | Out-Host } catch {
            Write-Warn "IvyeaAgent 服务暂未启动；打开 IvyeaOps 后会自动重试拉起。"
        }
        Write-Info "  IvyeaAgent 已就绪：$IvyeaBin"
    } else {
        Write-Warn "未检测到 ivyea.exe；IvyeaOps 仍可启动，但右下角 IvyeaAgent 会显示未连接。"
    }
} catch {
    Write-Fail "IvyeaAgent 安装未完成，请检查安装源或指定 IVYEA_AGENT_LOCAL。$_"
}

if ($env:IVYEA_OPS_INSTALL_LEGACY_AI -eq "1") {
    try {
        & powershell -NoProfile -ExecutionPolicy Bypass -File "$RepoRoot\scripts\install-components.ps1" -Component legacy
    } catch {
        Write-Warn "旧兼容组件 Hermes 安装失败（不影响 IvyeaOps 主程序）：$_"
        Write-Warn "稍后可运行：powershell -ExecutionPolicy Bypass -File scripts\install-components.ps1 -Component legacy"
    }
    Write-Host "  旧链路安装路径会被 IvyeaOps 自动发现；如未识别，可在「系统配置 → 智能体」里填路径。" -ForegroundColor Yellow
}

# ── 5. 桌面快捷方式（默认后台启动，不常驻终端窗口）──────────────────────────────
$Launcher = "$RepoRoot\启动 IvyeaOps (后台).vbs"
$DebugLauncher = "$RepoRoot\启动 IvyeaOps.bat"
if (-not (Test-Path $Launcher)) {
    Write-Warn "未找到「启动 IvyeaOps (后台).vbs」，将退回使用可见窗口启动器。"
    $Launcher = $DebugLauncher
}
if (-not (Test-Path $Launcher)) {
    Write-Warn "未找到启动器，跳过快捷方式创建。"
}
if (Test-Path $Launcher) {
try {
    $Desktop = [Environment]::GetFolderPath("Desktop")
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut("$Desktop\IvyeaOps.lnk")
    $Shortcut.TargetPath = $Launcher
    $Shortcut.WorkingDirectory = $RepoRoot
    $Shortcut.Description = "启动 IvyeaOps 工作台"
    $ShortcutIcon = "$RepoRoot\client\public\favicon.ico"  # 圆角多尺寸 ICO，用于 Windows 桌面快捷方式
    if (Test-Path $ShortcutIcon) {
        $Shortcut.IconLocation = $ShortcutIcon
    }
    $Shortcut.Save()
    Write-Info "  桌面快捷方式已创建：IvyeaOps"
} catch {
    Write-Warn "桌面快捷方式创建失败（不影响使用），可手动双击「启动 IvyeaOps.bat」。"
}
}

# ── 6. 完成 / 可选立即启动 ────────────────────────────────────────────────────
Write-Host ""
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host "  IvyeaOps 安装完成！" -ForegroundColor Green
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Green
Write-Host ""
Write-Host "  以后双击桌面「IvyeaOps」即可后台启动，不会常驻终端窗口。"
Write-Host "  需要停止后台服务时，双击「停止 IvyeaOps.bat」。"
Write-Host "  如果需要查看启动日志/排错，可双击「启动 IvyeaOps.bat」（可见窗口模式）。"
Write-Host "  想让同一局域网（同 Wi-Fi/路由器）下的其他电脑、手机也能用？"
Write-Host "    双击「启动 IvyeaOps (局域网共享).bat」——它会自动探测本机 IP、放行防火墙，"
Write-Host "    并在窗口里显示让别人访问的网址，对方浏览器打开即可，无需安装任何东西。" -ForegroundColor Yellow
Write-Host "  首次登录后会有向导，按提示连上 AI 模型即可用全部 AI 功能。"
Write-Host "  注意：Windows 上终端(PTY)板块不可用，其余功能均正常。"
Write-Host ""
$go = Read-Host "现在就启动吗？(Y/n)"
if ($go -ne "n" -and $go -ne "N") {
    Start-Process -FilePath $Launcher
}
