#!/usr/bin/env bash
# Update a clean uninstalled source checkout only. See docs/UPGRADE.md.
set -euo pipefail

unset CDPATH
cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"

GREEN="\033[32m"; YELLOW="\033[33m"; RED="\033[31m"; RESET="\033[0m"
info() { echo -e "${GREEN}[IvyeaOps]${RESET} $*"; }
warn() { echo -e "${YELLOW}[IvyeaOps]${RESET} $*"; }
die()  { echo -e "${RED}[IvyeaOps] ERROR${RESET} $*" >&2; exit 1; }

[ -d .git ] || die "请使用独立的新源码副本，禁止覆盖安装目录。"
info "拉取最新代码（你的 server/.env 与 data/ 数据不会被改动）..."
git fetch || die "无法取得目标版本"
upstream=$(git rev-parse --verify '@{upstream}^{commit}') || die "请先核实更新分支"
[ "$(git show "$upstream:docs/history-writer.txt")" = ivyea-history-v2 ] || die "更新目标不兼容历史库，保留当前代码"
# Refuse before changing the checkout or invoking an installer.
source "$REPO_ROOT/scripts/client-paths.sh"
require_local_client_paths "$REPO_ROOT"
require_build_node
if [ -e data ] || [ -L data ] || [ -e server/.env ] || [ -e server/.venv ] ||
   [ -n "${IVYEA_OPS_DATA_DIR:-}" ] || [ -n "${IVYEA_OPS_ROOT:-}" ]; then
  die "禁止原地更新运行环境，请按 docs/UPGRADE.md 在独立目录隔离升级"
fi
[ "$(git show "$upstream:docs/data-generation.txt")" = ivyea-generation-v3 ] || die "目标缺少当前数据代次协议"
git cat-file -e "$upstream:server/app/core/history_heads.py" || die "目标缺少历史写入准入"
git cat-file -e "$upstream:server/app/core/risk_audit.py" || die "目标缺少业务审计回执"
git cat-file -e "$upstream:server/app/core/generation.py" || die "目标缺少恢复点校验"
git cat-file -e "$upstream:server/ivyeaops_asgi.py" || die "目标缺少安全启动入口"
if ! git merge --ff-only "$upstream"; then
  die "快进更新失败：可能你本地改过被追踪的文件，或有冲突。
     先用  git stash   暂存本地改动，再重跑本脚本；
     或   git status   查看冲突后处理。"
fi

info "新源码已就绪，请核对配套版本和权限，再运行 bash scripts/install.sh。旧服务未变更。"
