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
    # Source provenance supplements, and never substitutes for, the vulnerability scan.
    python -B docs/qa-audit/checks/agent_source.py "$out/site" || rc=$?
    "$py" -IB -m pip_audit --path "$out/site" -f json -o "$out/python.json" || rc=$?
    "$py" -IB - "$out" <<'PY'
from importlib import metadata
import json
from pathlib import Path
import sys
from packaging.utils import canonicalize_name
from packaging.version import Version

out = Path(sys.argv[1])
pkgs = json.loads((out / "python.json").read_text(encoding="utf-8"))["dependencies"]
problems = [(p["name"], p.get("version"), p.get("vulns"), p.get("skip_reason"))
            for p in pkgs if p.get("vulns") or p.get("skip_reason")]
print("Distributions", len(pkgs), problems)
expected = set()
for line in Path("server/locks/linux-312.txt").read_text(encoding="utf-8").splitlines():
    line = line.partition("#")[0].strip()
    if line:
        name, version = line.split("==")
        expected.add((canonicalize_name(name), Version(version)))
actual = {(canonicalize_name(d.metadata["Name"]), Version(d.version))
          for d in metadata.distributions(path=[str(out / "site")])}
covered = {(canonicalize_name(p["name"]), Version(p["version"]))
           for p in pkgs if p.get("version") and not p.get("skip_reason")}
print("Locked", len(expected), "installed", len(actual), "covered", len(covered))
print("Missing from runtime", sorted(expected - actual))
print("Not audited", sorted(actual - covered))
assert len(pkgs) >= 44 and all(not p.get("skip_reason") for p in pkgs)
assert expected and expected <= actual and actual == covered
assert {"ivyea-agent", "pillow", "playwright", "imageio-ffmpeg"} <= {name for name, version in actual}
assert {"pip", "setuptools", "wheel"}.isdisjoint(name for name, version in actual)
assert not problems
PY
    exit "$rc"
fi

file=Linux-64bit.tar.gz
sha=c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6
curl --retry 2 -fsSL "https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_$file" -o "$out/$file"
python -IB -c 'import hashlib,sys;assert hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()==sys.argv[2]' "$out/$file" "$sha"
tar xzf "$out/$file" -C "$out" trivy
"$out/trivy" --version
"$out/trivy" image --scanners vuln --timeout 12m --no-progress --format json --list-all-pkgs \
    -o "$out/scan.json" --image-src docker "$image"
python -IB - "$out/scan.json" "$digest" <<'PY'
import collections
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    report = json.load(stream)
assert report["Metadata"]["ImageID"] == sys.argv[2], "scanner image ID mismatch"
rows = report["Results"]
packages = {(p["Name"],p["Version"]) for r in rows for p in r.get("Packages",[])}
hits = {(v["PkgName"],v["InstalledVersion"],v["VulnerabilityID"],v["Severity"]) for r in rows for v in r.get("Vulnerabilities",[])}
print("components",len(packages),"findings",len(hits),dict(collections.Counter(v[3] for v in hits)))
print("identified",[p for p in sorted(packages) if p[0].lower() in ('pillow','chromium','google-chrome-stable','ffmpeg','node','playwright','ivyea-agent','cryptography','nodejs')])
for r in rows:
    for issue in r.get("Vulnerabilities",[]):
        if issue["PkgName"] == "setuptools":
            print("setuptools advisory source",r.get("Target"),issue["VulnerabilityID"],issue.get("PkgPath"))
print("critical",[v for v in sorted(hits) if v[3]=='CRITICAL'])
print("affected packages",collections.Counter(v[0] for v in hits if v[3] in ('HIGH','CRITICAL')))
print("unique advisories",len({v[2] for v in hits}))
top = {(v["PkgName"],v["InstalledVersion"],v["VulnerabilityID"],v["Severity"],v.get("FixedVersion") or "-",v.get("Status") or "-") for r in rows for v in r.get("Vulnerabilities",[]) if v["Severity"] in ("CRITICAL","HIGH")}
print("unique high or critical",len({v[2] for v in top}))
print("high or critical with listed fix",sum(row[4] != "-" for row in top))
for row in sorted(top):
    print("triage",*row)
os_names = {p["Name"].split(":")[0] for r in rows if r.get("Class") == "os-pkgs" for p in r.get("Packages", [])}
lang_names = {re.sub(r"[-_.]+", "-", p["Name"]).lower() for r in rows if r.get("Class") == "lang-pkgs"
              for p in r.get("Packages", [])}
missing_os = {"libxml2", "libsqlite3-0", "libexpat1", "python3.12", "google-chrome-stable", "login", "passwd"} - os_names
missing_python = {"ivyea-agent", "pillow", "playwright", "cryptography", "imageio-ffmpeg"} - lang_names
print("Missing OS packages", sorted(missing_os), "missing Python packages", sorted(missing_python))
assert packages and not hits
assert not missing_os and not missing_python, "missing scan coverage"
PY
