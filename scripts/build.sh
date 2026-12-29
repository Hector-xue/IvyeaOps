#!/usr/bin/env bash
# Build the React client into client/dist.
# After this, `systemctl restart ivyea-ops` (FastAPI will serve dist/).
set -e
unset CDPATH
cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"
source "$REPO_ROOT/scripts/client-paths.sh"
require_local_client_paths "$REPO_ROOT"
require_build_node
cd "$REPO_ROOT/client"
NODE_ENV=development npm ci
require_local_client_paths "$REPO_ROOT"
npm run build
echo "Built into $(pwd)/dist"
