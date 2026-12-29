#!/usr/bin/env bash
# npm ci empties node_modules. The build also prunes files in dist.
# Check the parent first, including dangling links, without following it.
require_local_client_paths() {
  local relative
  for relative in client client/node_modules client/dist client/dist/assets client/dist/index.html; do
    if [ -L "$1/$relative" ]; then
      printf '拒绝写入链接 %s。请使用独立工作副本和本地目录，保留共享目标。\n' "$relative" >&2
      return 1
    fi
  done
}

# Intersection of the source lock's Node constraints (entities, Vite and Router).
require_build_node() {
  local version npm_version
  version=$(node --version 2>/dev/null) || version=""
  if [[ "$version" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] &&
     (( BASH_REMATCH[1] >= 22 || (BASH_REMATCH[1] == 20 && BASH_REMATCH[2] >= 19) )) &&
     npm_version=$(npm --version 2>/dev/null) &&
     [[ "$npm_version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    return 0
  fi
  echo "Source build requires Node.js 20.19.x or later 20.x, or >=22, with npm. Use a maintained LTS." >&2
  return 1
}
