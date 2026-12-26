#!/usr/bin/env bash
# An isolated copy ensures local settings, caches, and generated files never enter a test.
set -euo pipefail
test -f server/conftest.py
test -f client/package-lock.json
suite=${1:?contracts metrics tools browser dependencies policy}
mkdir -p "$2"
out=$(cd "$2" && pwd)
test -z "$(ls -A "$out")"
work=$(mktemp -d)
trap 'python -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$work"' EXIT
qa=docs/qa-audit
check=$qa/checks
base=${BASE_SHA:-}
deep=${DEEP_QA:-false}
if [[ $suite == dependencies ]]; then
  # The package registries receive public dependency names and versions only.
  rc=0
  (cd client && npm audit --audit-level=high --json) >"$out/npm.json" || rc=1
  pip-audit -r server/requirements.txt --format json --output "$out/pip.json" || rc=1
  exit "$rc"
fi
if [[ $suite == contracts ]]; then
  python "$check/gate.py" changes "$base" >"$out/diff.txt" 2>&1 || { cat "$out/diff.txt"; exit 1; }
  previous=$(git describe --tags --match 'v[0-9]*' --abbrev=0 HEAD^)
  echo "$previous" >"$out/upgrade-from.txt"
  mkdir "$work/previous"
  git archive "$previous" | tar xf - -C "$work/previous"
fi
mkdir -p "$work/src" "$work/home" "$work/tmp"
git ls-files -z --cached |
  tar --exclude=.env --exclude=node_modules --exclude='*.sqlite3*' --exclude='*.db' --null -T - -cf - | tar -C "$work/src" -xf -
if [[ "$suite" != policy ]]; then
  ln -s "$PWD/client/node_modules" "$work/src/client/node_modules"
  if [[ "$suite" == metrics || "$suite" == browser ]]; then cp -R client/dist "$work/src/client/"; fi
fi
if [[ $suite == tools ]]; then
  test -f ../ivyea-agent/ivyea_agent/desk/node.py
  ln -s "$(cd ../ivyea-agent && pwd)" "$work/ivyea-agent"
fi
cd "$work/src"
env -i PATH="$PATH" HOME="$work/home" TMPDIR="$work/tmp" PYTHONUTF8=1 LANG=C.UTF-8 \
    IVYEA_AGENT_AUTO_START=0 IVYEA_AGENT_URL=http://127.0.0.1:9 \
    suite="$suite" out="$out" work="$work" qa="$qa" check="$check" deep="$deep" bash -euo pipefail <<'ISOLATED' 2>&1 | tee "$out/log.txt"
rc=0
attempt() { "$@" || rc=1; }
case "$suite" in
  policy)
    attempt python "$check/test_policy.py"
    attempt python "$check/test_public_evidence.py"
    attempt python "$check/test_archives.py"
    attempt python "$check/mutations.py"
    attempt python "$qa/tools/check_registry.py" "$qa/tools/results.json" --self-test
    ;;
  contracts)
    duration=15
    if [[ "$deep" == true ]]; then duration=300; fi
    node "$check/client.cjs" "$out/client.json"
    attempt python "$check/journey.py" "$out" --previous "$work/previous" --seconds "$duration"
    attempt python "$check/inputs.py" "$out"
    attempt python "$check/startup.py" "$out"
    attempt python "$check/gate.py" cases "$out/inputs.json"
    attempt python "$check/gate.py" contracts "$out"
    attempt python "$check/watch.py" audit "$out"
    attempt python "$check/mutations.py"
    attempt python "$check/test_policy.py"
    attempt python "$check/test_public_evidence.py"
    attempt python "$check/test_archives.py"
    ;;
  metrics)
    cd server
    export QA_METRICS_SHOTS="$out/shots" QA_METRICS_JSON="$out/cases.json"
    attempt python -m pytest "../$qa/metrics/test_metrics.py" "../$qa/metrics/browser_metrics.py" --timeout=240 --tb=short --junitxml="$out/metrics.xml"
    attempt python "../$check/gate.py" junit "$out/metrics.xml"
    attempt python "../$check/gate.py" cases "$out/cases.json"
    ;;
  tools)
    attempt python "$qa/tools/probe.py" --out "$out"
    attempt python "$qa/tools/check_registry.py" "$out/results.json" --self-test
    attempt python "$check/gate.py" tools "$out/cases.json"
    attempt python -m pytest skills --junitxml="$out/skills.xml" -q
    attempt python "$check/gate.py" junit "$out/skills.xml"
    cd server
    export IVYEA_TEST_BROWSER=1 QA_TRACE="$out/api.ndjson" PYTHONPATH="$PWD/../$check"
    attempt python -m pytest tests -p trace_qa -q --timeout=150 --tb=short --junitxml="$out/all.xml"
    attempt python "../$check/gate.py" junit "$out/all.xml"
    attempt python "../$check/watch.py" server "$out"
    ;;
  browser)
    attempt python "$check/live.py" "$out/live"
    cd client
    node_modules/.bin/vite build --config vite.harness.config.ts --outDir "$work/bundle"
    attempt python "../$check/web.py" "$work/bundle" "$out/browser"
    attempt python "../$check/gate.py" junit "$out/browser/harness.xml"
    cd ..
    opts=()
    if [[ "$deep" != true ]]; then opts+=(--quick); fi
    attempt python "$qa/ui/run.py" --bundle "$work/bundle" --output "$out/ui" "${opts[@]}"
    attempt python "$qa/ui/fixture_check.py" --bundle "$work/bundle" --output "$out/ui/diagnostics"
    attempt python "$check/gate.py" cases "$out/ui/cases.json"
    ;;
  *) exit 2 ;;
esac
exit "$rc"
ISOLATED
