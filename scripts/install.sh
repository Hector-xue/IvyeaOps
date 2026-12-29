#!/usr/bin/env bash
# IvyeaOps one-shot install script for Linux
#
# What it does:
#   1. Checks Python 3.9+ and a compatible Node for source builds are available
#   2. Installs Python dependencies (pip)
#   3. Builds the React frontend (npm)
#   4. Generates server/.env with a random secret and an admin password hash
#   5. Prints next steps
#
# Usage:
#   bash scripts/install.sh
#
# To run as a non-root user, make sure you have write access to the repo
# directory and that pip/npm install directories are writable.

set -euo pipefail
umask 077

unset CDPATH
cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"
source "$REPO_ROOT/scripts/client-paths.sh"
require_local_client_paths "$REPO_ROOT"

# ── Colour helpers ────────────────────────────────────────────────────────────
GREEN="\033[32m"; YELLOW="\033[33m"; RED="\033[31m"; RESET="\033[0m"
info()  { echo -e "${GREEN}[IvyeaOps]${RESET} $*"; }
warn()  { echo -e "${YELLOW}[IvyeaOps]${RESET} $*"; }
die()   { echo -e "${RED}[IvyeaOps] ERROR${RESET} $*" >&2; exit 1; }

# Never replace dependencies for an installation that already holds state.
if [ -L data ] || [ -n "${IVYEA_OPS_DATA_DIR:-}" ] || [ -n "${IVYEA_OPS_ROOT:-}" ]; then
  die "请在独立新目录安装，旧实例按 docs/UPGRADE.md 停写后隔离升级"
fi
if [ -L server ] || [ -L server/.env ] || [ -L server/.venv ]; then
  die "安装路径不能使用共享链接"
fi
if [ -f server/.env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      *IVYEA_OPS_DATA_DIR*|*IVYEA_OPS_ROOT*) die "已配置数据路径，请使用独立安装目录" ;;
    esac
  done < server/.env
fi
if [ -d data ]; then
  shopt -s nullglob dotglob
  existing=(data/*)
  shopt -u nullglob dotglob
  (( ${#existing[@]} == 0 )) || die "已存在数据，禁止原地安装。请查看 docs/UPGRADE.md"
fi
if [ -f VERSION ] && [ ! -e .git ]; then
  for required in server/app/main.py server/ivyeaops_asgi.py server/app/core/writer.py server/app/core/generation.py server/app/core/history_heads.py server/app/core/risk_audit.py server/app/core/browser_driver.py docs/data-generation.txt server/app/core/browser_path.py server/requirements.txt server/locks/linux-312.txt docs/history-writer.txt; do
    [ -s "$required" ] || die "安装包不完整：$required"
  done
  [ "$(<docs/data-generation.txt)" = ivyea-generation-v3 ] || die "数据代次协议不匹配"
  [ "$(<docs/history-writer.txt)" = ivyea-history-v2 ] || die "历史协议不兼容"
  [ -s client/dist/index.html ] || [ -f client/package.json ] || die "安装包缺少前端"
fi

# ── 1. Prerequisite checks ────────────────────────────────────────────────────
info "Checking prerequisites..."

PYTHON=""
for bin in python3 python; do
  if command -v "$bin" &>/dev/null; then
    ver=$("$bin" -c "import sys; print(sys.version_info[:2])")
    major=$("$bin" -c "import sys; print(sys.version_info.major)")
    minor=$("$bin" -c "import sys; print(sys.version_info.minor)")
    if [ "$major" -gt 3 ] || { [ "$major" -eq 3 ] && [ "$minor" -ge 9 ]; }; then
      PYTHON="$bin"
      break
    fi
  fi
done
[ -n "$PYTHON" ] || die "Python 3.9+ is required. Install it with your package manager and re-run."

# 预构建发行包已自带 client/dist —— 此时无需 Node/npm 与前端构建。
PREBUILT=0
[ ! -e "$REPO_ROOT/.git" ] && [ -f "$REPO_ROOT/client/dist/index.html" ] && PREBUILT=1

if [ "$PREBUILT" = 0 ]; then
  require_build_node
fi

info "  Python: $($PYTHON --version)"
if [ "$PREBUILT" = 1 ]; then
  info "  检测到预构建前端 dist —— 跳过 Node 与前端构建。"
else
  info "  Node:   $(node --version)"
  info "  npm:    $(npm --version)"
fi

# ── 1.5 China mirror auto-detection ───────────────────────────────────────────
# pip (PyPI) and npm are slow/unreliable from mainland China. If google is
# unreachable we assume a mainland network and route both through fast domestic
# mirrors (Tsinghua PyPI + npmmirror). Override: IVYEA_CN=1 (force on) /
# IVYEA_CN=0 (force off).
PIP_MIRROR=""
NPM_MIRROR=""
_use_cn=""
case "${IVYEA_CN:-auto}" in
  1) _use_cn=1 ;;
  0) _use_cn="" ;;
  *) curl -fsS -o /dev/null -m 4 https://www.google.com 2>/dev/null || _use_cn=1 ;;
esac
GH_PROXY=""
if [ -n "$_use_cn" ]; then
  info "检测到国内网络 —— 启用清华 PyPI + 淘宝 npm 镜像加速（设 IVYEA_CN=0 可关闭）"
  PIP_MIRROR="-i https://pypi.tuna.tsinghua.edu.cn/simple"
  NPM_MIRROR="--registry=https://registry.npmmirror.com"
  export PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
  export npm_config_registry="https://registry.npmmirror.com"
  # uv / pip based optional tools also honour these.
  export UV_DEFAULT_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"
  export UV_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
  # Never change the user's global Git configuration.
  if [ -n "${IVYEA_GH_PROXY:-}" ] && [ "$IVYEA_GH_PROXY" != "none" ]; then
    GH_PROXY="$IVYEA_GH_PROXY"
  fi
fi

# ── 2. Python dependencies (in an isolated venv) ──────────────────────────────
# A venv avoids polluting system Python and, crucially, sidesteps PEP 668
# ("externally-managed-environment") which makes `pip install` into the system
# interpreter fail outright on modern Debian/Ubuntu/Fedora.
info "Creating Python virtualenv (server/.venv)..."
cd "$REPO_ROOT/server"
VENV_DIR="$REPO_ROOT/server/.venv"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  if ! $PYTHON -m venv "$VENV_DIR" 2>/dev/null; then
    die "Failed to create a virtualenv. On Debian/Ubuntu install it first:
       sudo apt install python3-venv
     then re-run this script."
  fi
fi
VENV_PY="$VENV_DIR/bin/python"

info "Installing Python dependencies..."
# shellcheck disable=SC2086  # $PIP_MIRROR is intentionally word-split (URL, no spaces)
"$VENV_PY" -m pip install -q $PIP_MIRROR --upgrade pip
# Bash 3.2 treats an empty array as unset under -u. Expand optional flags only when present.
constraints=()
if [ -f ../VERSION ] && [ ! -s locks/linux-312.txt ]; then die "发布锁文件不完整"; fi
if [ -f locks/linux-312.txt ] && "$VENV_PY" -c 'import sys;sys.exit(not (sys.platform=="linux" and sys.version_info[:2]==(3,12)))'; then
  constraints=(-c "$REPO_ROOT/server/locks/linux-312.txt")
elif [ -f locks/macos-312.txt ] && "$VENV_PY" -c 'import sys;sys.exit(not (sys.platform=="darwin" and sys.version_info[:2]==(3,12)))'; then
  constraints=(-c "$REPO_ROOT/server/locks/macos-312.txt")
fi
"$VENV_PY" -m pip install -q $PIP_MIRROR ${constraints[@]+"${constraints[@]}"} -r requirements.txt
info "  Python deps installed into server/.venv."
unset PLAYWRIGHT_NODEJS_PATH
driver=$("$VENV_PY" -IB app/core/browser_driver.py --prepare) || \
  die "随包驱动启动失败。Linux 请检查 libatomic.so.1（libatomic 或 libatomic1）及平台兼容性。"
if [ -n "$driver" ]; then export PLAYWRIGHT_NODEJS_PATH="$driver"; fi
if ! "$VENV_PY" -c 'from app.core.browser_path import _browser_bin; raise SystemExit(0 if _browser_bin() else 1)'; then
  info "Preparing the browser for website sign-in..."
  BROWSER_ARGS=()
  if [ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ]; then
    export PLAYWRIGHT_BROWSERS_PATH=/opt/ivyea-browsers
    if command -v apt-get >/dev/null; then BROWSER_ARGS+=(--with-deps); fi
  fi
  "$VENV_PY" -m playwright install --no-shell chromium ${BROWSER_ARGS[@]+"${BROWSER_ARGS[@]}"} || warn "未能准备网页登录浏览器，接口登录仍可使用。"
fi

# ── 3. Frontend build（预构建包已自带 dist 则整段跳过）───────────────────────────
if [ "$PREBUILT" = 0 ]; then
info "Building frontend..."
cd "$REPO_ROOT/client"

# The production bundle is large; vite/rollup peaks around 1.5–2 GB RAM. On small
# cloud servers the build gets OOM-killed *silently* (exit 137, no message). If
# RAM is tight and we're root, add a temporary swapfile so the build survives.
ram_mb=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
swap_mb=$(awk '/SwapTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 0)
if [ "${ram_mb:-0}" -lt 1900 ] && [ "${swap_mb:-0}" -lt 1024 ] && [ "$(id -u)" = 0 ] && [ ! -e /swapfile ]; then
  warn "内存偏小（${ram_mb}MB），前端构建可能 OOM —— 临时创建 2G swap..."
  if (fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 2>/dev/null) \
       && chmod 600 /swapfile && mkswap /swapfile >/dev/null 2>&1 && swapon /swapfile 2>/dev/null; then
    info "  已启用 2G swap（/swapfile；装完想移除：swapoff /swapfile && rm /swapfile）。"
  else
    warn "  swap 创建失败；若构建报 Killed 即为内存不足，请手动加 swap 或换 ≥2G 内存的机器。"
  fi
fi

# No --silent: a hidden npm failure here is exactly what makes the install look
# like it "just stopped". Show output so errors are visible.
# shellcheck disable=SC2086  # $NPM_MIRROR is intentionally word-split
# NODE_ENV=development 确保安装 devDependencies（vite/tsc）。不用 --include=dev flag：
# 该 flag 在部分 npm 版本上会触发 "Exit handler never called!" 崩溃，用环境变量等效更稳。
require_local_client_paths "$REPO_ROOT"
if ! NODE_ENV=development npm ci --no-audit --no-fund $NPM_MIRROR; then
  die "npm ci 失败（详见上方错误）。常见：npm 镜像/网络、磁盘空间不足。"
fi
# Cap node heap so the build is gentler on RAM (helps small servers + swap).
require_local_client_paths "$REPO_ROOT"
if ! NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=1536}" npm run build; then
  die "前端构建失败。若上面显示 'Killed' 即为内存不足（OOM）：加 swap 或换 ≥2G 内存的机器后重试。"
fi
[ -f "$REPO_ROOT/client/dist/index.html" ] || die "构建未产出 client/dist/index.html，请检查上方报错。"
info "  Frontend built into client/dist."
else
  info "  使用预构建前端 client/dist（已跳过构建）。"
fi
cd "$REPO_ROOT"

# ── 4. Generate server/.env ──────────────────────────────────────────────────
cd "$REPO_ROOT/server"
ENV_FILE=".env"

if [ -f "$ENV_FILE" ]; then
  warn ".env already exists — keeping configuration."
else
  info "Generating server/.env..."

  SECRET=$("$VENV_PY" -c "import secrets; print(secrets.token_urlsafe(32))")

  echo ""
  echo "  Set an admin password for the web UI (press Enter to auto-generate one)."
  # Hash directly with the venv's bcrypt and capture ONLY the bare hash.
  # (Do NOT pipe `python -m app.core.hashpw` here — that helper prints
  # human-facing instructions, which would corrupt .env.)
  read -rsp "  Admin password: " PW || die "安装需要交互输入，请在本地终端运行"
  echo ""
  GENERATED_PW=""
  if [ -z "$PW" ]; then
    PW=$("$VENV_PY" -c "import secrets; print(secrets.token_urlsafe(9))")
    GENERATED_PW="$PW"
  fi
  PW_HASH=$(printf %s "$PW" | "$VENV_PY" -c "import bcrypt,sys; print(bcrypt.hashpw(sys.stdin.buffer.read(), bcrypt.gensalt()).decode())")

  # Detect public hostname (best-effort)
  HOSTNAME_GUESS=""
  if command -v hostname &>/dev/null; then
    HOSTNAME_GUESS=$(hostname -f 2>/dev/null || hostname 2>/dev/null || true)
  fi

  cat > "$ENV_FILE" <<EOF
# Generated by scripts/install.sh — edit as needed.
# See docs/CONFIG.md for the full reference.

IVYEA_OPS_HOST=127.0.0.1
IVYEA_OPS_PORT=8001
IVYEA_OPS_DEV=0

# Session signing key (keep secret, do not change once set)
IVYEA_OPS_SECRET=${SECRET}

IVYEA_OPS_USER=admin
IVYEA_OPS_PASSWORD_HASH=${PW_HASH}

# Set this to your public URL (used for CSRF protection)
IVYEA_OPS_ALLOWED_ORIGINS=http://127.0.0.1:8001
# IVYEA_OPS_ALLOWED_ORIGINS=https://${HOSTNAME_GUESS:-ops.example.com}
EOF

  info "  server/.env created."
  if [ -n "$GENERATED_PW" ]; then
    echo ""
    warn "★ 已自动生成管理员密码：${GENERATED_PW}"
    warn "  用户名 admin，请记下来；可在网页「系统配置 → 账号安全」里修改。"
  fi
fi

# ── 5. Ensure data directory ──────────────────────────────────────────────────
cd "$REPO_ROOT"
mkdir -p data

# ── 5.5 Built-in IvyeaAgent runtime ───────────────────────────────────────────
# IvyeaAgent replaces the old default Hermes + Ollama deployment path:
# one Python package provides Agent, knowledge base, and local retrieval.
echo ""
info "安装内置 IvyeaAgent（Agent + 知识库 + 本地检索）..."
IVYEA_AGENT_BIN="$VENV_DIR/bin/ivyea"
IVYEA_AGENT_SOURCE="${IVYEA_AGENT_LOCAL:-}"
if [ ! -x "$IVYEA_AGENT_BIN" ] || [ -n "$IVYEA_AGENT_SOURCE" ] || [ -n "${IVYEA_AGENT_REF:-}" ] || [ -f "$REPO_ROOT/agent/pyproject.toml" ]; then
  # Agent source shipped inside the prebuilt bundle → install OFFLINE, no git/proxy.
  if [ -z "$IVYEA_AGENT_SOURCE" ] && [ -f "$REPO_ROOT/agent/pyproject.toml" ]; then
    IVYEA_AGENT_SOURCE="$REPO_ROOT/agent"
  fi
  if [ -z "$IVYEA_AGENT_SOURCE" ] && [ -z "${IVYEA_AGENT_REF:-}" ] && [ -d "$REPO_ROOT/../ivyea-agent" ]; then
    IVYEA_AGENT_SOURCE="$REPO_ROOT/../ivyea-agent"
  fi
  if [ -n "$IVYEA_AGENT_SOURCE" ]; then
    [ -f "$IVYEA_AGENT_SOURCE/pyproject.toml" ] || die "IvyeaAgent 本地安装源不完整"
    info "  从本地源码安装 IvyeaAgent：$IVYEA_AGENT_SOURCE"
    "$VENV_PY" -m pip install ${constraints[@]+"${constraints[@]}"} -e "$IVYEA_AGENT_SOURCE" $PIP_MIRROR
  else
    IVYEA_AGENT_REPO="${IVYEA_AGENT_REPO:-https://github.com/Hector-xue/ivyea-agent.git}"
    # 无法确认版本时不要换装其他版本。
    if [ -z "${IVYEA_AGENT_REF:-}" ]; then
      if ! IVYEA_AGENT_REF="$(curl -fsSL --max-time 8 \
        -H 'Accept: application/vnd.github+json' \
        https://api.github.com/repos/Hector-xue/ivyea-agent/releases/latest 2>/dev/null \
        | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null)" \
        || [[ ! "$IVYEA_AGENT_REF" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        die "无法确认 IvyeaAgent 最新正式版本，请指定 IVYEA_AGENT_REF 或 IVYEA_AGENT_LOCAL。"
      fi
    fi
    if [ -n "$IVYEA_AGENT_REF" ]; then
      info "  从 Git 安装 IvyeaAgent：$IVYEA_AGENT_REF"
      if [ -n "$GH_PROXY" ] && [[ "$IVYEA_AGENT_REPO" == https://github.com/* ]]; then
        IVYEA_AGENT_REPO="$GH_PROXY$IVYEA_AGENT_REPO"
      fi
      "$VENV_PY" -m pip install ${constraints[@]+"${constraints[@]}"} "git+$IVYEA_AGENT_REPO@$IVYEA_AGENT_REF" $PIP_MIRROR || \
        die "IvyeaAgent 安装失败，请核对依赖和指定版本。"
    fi
  fi
fi
"$VENV_PY" -m pip check
if [ -x "$IVYEA_AGENT_BIN" ]; then
  "$VENV_PY" -IB - "${IVYEA_AGENT_SOURCE:-}" "${IVYEA_AGENT_REF:-}" <<'VERIFY'
from importlib.metadata import version
import ivyea_agent
from pathlib import Path
import re
import sys

source, ref = sys.argv[1:]
installed = version("ivyea-agent")
if installed != ivyea_agent.__version__:
    raise SystemExit("Installed Agent version mismatch")
if source:
    if Path(ivyea_agent.__file__).resolve().parent != (Path(source)/"ivyea_agent").resolve():
        raise SystemExit("Installed Agent source mismatch")
    print("Local IvyeaAgent (source, not a release attestation)", installed)
elif re.fullmatch(r"v\d+\.\d+\.\d+", ref) and "v" + installed != ref:
    raise SystemExit("Installed Agent tag mismatch")
else:
    print("IvyeaAgent", installed)
VERIFY
  mkdir -p "$HOME/.ivyea/knowledge" "$HOME/.ivyea/models"
  if [ "${IVYEA_AGENT_AUTO_START:-1}" != "0" ]; then
  "$IVYEA_AGENT_BIN" self doctor || warn "IvyeaAgent doctor 有警告，可在 IvyeaOps 右下角 Agent 状态里查看。"
  "$IVYEA_AGENT_BIN" retrieval sync --json >/dev/null 2>&1 || true
  "$IVYEA_AGENT_BIN" self service-start --host 127.0.0.1 --port 8765 || \
    warn "IvyeaAgent 服务暂未启动；打开 IvyeaOps 后会自动重试拉起。"
  else
    info "  已跳过自动启动与同步，请在完成隔离核对后启动"
  fi
  info "  IvyeaAgent 已就绪：$IVYEA_AGENT_BIN"
else
  warn "未检测到 ivyea 命令；IvyeaOps 仍可启动，但右下角 IvyeaAgent 会显示未连接。"
fi

# ── 5.5 legacy optional components ────────────────────────────────────────────
# Hermes 只为明确选择旧链路的老部署保留（GBrain 已随知识库迁到 IvyeaAgent 而移除）。
if [ "${IVYEA_OPS_INSTALL_LEGACY_AI:-0}" = "1" ]; then
  warn "正在安装兼容旧链路 Hermes。新部署不推荐；默认已由 IvyeaAgent 替代。"
  info "安装 Hermes Agent（官方安装器）..."
  curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash || \
    warn "Hermes 安装失败，可稍后手动重试：curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash"

  info "  旧链路安装路径会被 IvyeaOps 自动发现；如未识别，可在「系统配置 → 智能体」里填路径。"
fi

"$VENV_PY" -m pip check

# ── 6. Done ───────────────────────────────────────────────────────────────────
echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo -e "${GREEN}  IvyeaOps install complete!${RESET}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo ""
echo "  Start the server:"
echo "    bash scripts/start.sh"
echo ""
echo "  Then open http://127.0.0.1:8001 in your browser."
echo "  A first-run wizard will guide you through agents + API keys."
echo ""
echo "  TIP: everything AI runs on one model. Connect it in"
echo "       系统配置 → AI 模型 (any OpenAI-compatible model + key)."
echo ""
echo "  For production deploy (nginx + systemd + certbot):"
echo "    See docs/INSTALL.md  (set PYTHON_BIN=server/.venv/bin/python)"
echo ""
