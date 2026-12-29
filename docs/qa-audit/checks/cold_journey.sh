#!/usr/bin/env bash
# Execute only in the isolated checkout made by run.sh. A private Linux runner
# may invoke this explicitly inside a fresh mount + network namespace with
# the same sibling previous/server layout and a trusted, system-readable Python.
set -euo pipefail
umask 077
[[ $(id -u) == 0 && $(uname -s) == Linux && "$#" == 2 ]]
[[ $(readlink /proc/self/ns/mnt) != "$(readlink /proc/1/ns/mnt)" ]]
[[ $(readlink /proc/self/ns/net) != "$(readlink /proc/1/ns/net)" ]]
[[ -f server/app/main.py && -f ../previous/server/app/main.py && -f scripts/stage_upgrade.py ]]
python=$(realpath -e "$1")
[[ -x $python && ( $python == /opt/hostedtoolcache/Python/*/x64/bin/python3.* || $python == /usr/bin/python3.* ) ]]
[[ $2 =~ ^[1-9][0-9]*$ && $2 -le 600 ]]
check=docs/qa-audit/checks
for path in server ../previous/server scripts/stage_upgrade.py "$check/journey.py" "$check/trace_qa.py" "$check/cold_journey.py"; do
  [[ -z $(find "$path" ! -type d ! -type f -print -quit) ]]
done
lab=$(mktemp -d /ivyea-journey.XXXXXXXX)
[[ $lab =~ ^/ivyea-journey\.[a-zA-Z0-9]{8}$ ]]
cleanup() {
  cd /
  if mountpoint -q "$lab/vault"; then umount "$lab/vault" || return 1; fi
  "$python" -IB -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' "$lab"
}
trap cleanup EXIT
mkdir "$lab"/{previous,scripts,vault}
cp -R server "$lab/"
cp -R ../previous/server "$lab/previous/"
cp scripts/stage_upgrade.py "$lab/scripts/"
cp "$check"/{journey.py,trace_qa.py,cold_journey.py} "$lab/"
cd "$lab"
chmod 0755 .
chmod 0755 previous
chmod -R a+rX,go-w server previous/server
chmod 0644 journey.py trace_qa.py
mount -t tmpfs -o size=384m,mode=0711,nosuid,nodev,noexec tmpfs vault
rc=0
"$python" -B journey.py evidence --previous previous --seconds "$2" 1>&2 || rc=$?
# Exercise actual chown and chroot in this same credential-free Linux namespace.
# Run the original custody cases separately from the unprivileged server suite.
mkdir -p evidence custody-home custody-temp
(
  export HOME="$lab/custody-home" TMPDIR="$lab/custody-temp"
  cd server
  "$python" -B -m pytest custody/test_stage_root.py --timeout=120 -q --tb=short \
    --junitxml="$lab/evidence/custody.xml"
) 1>&2 || rc=1
# Return only named receipts from this run. Never export application roots or worker logs.
files=()
for name in journey.json journey.ndjson routes.json db.json dispatch.json reads.json perf.json cold-journey.json custody.xml; do
  if [[ -f evidence/$name && ! -L evidence/$name ]]; then files+=("$name"); fi
done
(( ${#files[@]} > 0 )) || exit 1
tar -C evidence --no-recursion -cf - -- "${files[@]}"
exit "$rc"
