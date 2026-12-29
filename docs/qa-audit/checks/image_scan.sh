#!/usr/bin/env bash
# Scan the single local image already built by container.sh. Never start it or pull a substitute.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || exit 2
[[ "${RUNNER_OS:-}" == Linux && "${RUNNER_ARCH:-}" == X64 ]] || exit 2
[[ "${GITHUB_RUN_ID:-}" =~ ^[0-9]+$ && "${GITHUB_RUN_ATTEMPT:-}" =~ ^[0-9]+$ ]] || exit 2
[[ $# == 1 && ( "$1" == python || "$1" == trivy ) ]] || exit 2
cd "${GITHUB_WORKSPACE:?}"
test "$(git rev-parse HEAD)" = "${GITHUB_SHA:?}"
test ! -e .env && test ! -e server/.env || exit 2
image="ops-test-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
digest=$(docker image inspect --format '{{.Id}}' "$image")
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
echo "Scan $1 / $image / $digest"
out=$(mktemp -d "${RUNNER_TEMP:?}/image-$1.XXXXXXXX")
if [[ "$1" == python ]]; then
    id=$(docker create --pull=never --network none "$digest")
    trap 'docker rm "$id"' EXIT
    docker cp "$id:/opt/ivyea/lib/python3.12/site-packages" "$out/site"
    docker cp "$id:/usr/lib/python3.12" "$out/base"
    # Noble's distro interpreter and the service environment are inspected separately.
    python -IB - "$out" <<'PY'
from importlib import metadata
from pathlib import Path
import sys
for layer in ("site", "base"):
    path = Path(sys.argv[1]) / layer
    names = [(p.name, p.version) for p in metadata.distributions(path=[str(path)])
             if p.name.lower() in ("pip", "setuptools")]
    pins = path / "pip/_vendor/vendor.txt"
    declarations = [s for s in pins.read_text().splitlines() if "setuptools" in s] if pins.exists() else []
    print(layer, names, "pins", declarations, "index modules", [str(p.relative_to(path))
                                                                for p in path.rglob("package_index.py")])
PY
    # Keep the scanner and its dependencies separate from both the contracts job and the image.
    python -IB -m venv "$out/tools"
    py="$out/tools/bin/python"
    "$py" -IB -m pip install pip-audit
    rc=0
    # Validate the scanner exit code and each finding together with the independent Git checks.
    "$py" -IB -m pip_audit --path "$out/site" -f json -o "$out/python.json" || rc=$?
    "$py" -B docs/qa-audit/checks/agent_source.py "$out/site" "$out/python.json" "$rc"
    exit 0
fi

file=Linux-64bit.tar.gz
sha=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
curl --retry 2 -fsSL "https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_$file" -o "$out/$file"
python -IB -c 'import hashlib,sys;assert hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()==sys.argv[2]' "$out/$file" "$sha"
tar xzf "$out/$file" -C "$out" trivy
"$out/trivy" --version
"$out/trivy" image --scanners vuln --timeout 12m --no-progress --format json --list-all-pkgs \
    -o "$out/scan.json" --image-src docker "$image"
python -IB docs/qa-audit/checks/dependency_risk.py image "$out/scan.json" "$digest"
