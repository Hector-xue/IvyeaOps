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
repository=${GITHUB_REPOSITORY:-}
hosted=no
if [[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted &&
      ${RUNNER_OS:-} == Linux && ${repository,,} == hector-xue/ivyeaops ]]; then
  hosted=yes
fi
if [[ $suite == dependencies ]]; then
  # The package registries receive public dependency names and versions only.
  rc=0
  (cd client && npm audit --audit-level=high --json) >"$out/npm.json" || rc=1
  # Preserve scanner exit and JSON separately. Only the matched advisory outcome
  # can produce a warning, never a failed scanner or an incomplete package set.
  audit_python() {
    local target=$1 status=0
    shift
    pip-audit "$@" --format json --output "$out/$target.json" || status=$?
    printf '%s\n' "$status" >"$out/$target.exit"
  }
  audit_python pip -r server/requirements.txt
  python scripts/dependency_contract.py >"$out/platform-locks.txt" || rc=1
  python "$check/test_build_safety.py" >"$out/installer.txt" 2>&1 || rc=1
  for platform in linux macos windows; do
    audit_python "$platform" --no-deps --disable-pip -r "server/locks/$platform-312.txt"
  done
  if [[ "$rc" != 0 ]]; then exit "$rc"; fi
  python -IB "$check/dependency_risk.py" dependencies "$out"
  exit 0
fi
if [[ $suite == contracts ]]; then
  python "$check/gate.py" changes "$base" >"$out/diff.txt" 2>&1 || { cat "$out/diff.txt"; exit 1; }
  previous=$(git describe --tags --match 'v[0-9]*' --abbrev=0 HEAD^)
  echo "$previous" >"$out/upgrade-from.txt"
  mkdir "$work/previous"
  git archive "$previous" | tar xf - -C "$work/previous"
  # 固定未修复版本作旧写端覆盖负控。常规升级仍使用上一正式标签。
  mkdir "$work/history-old"
  git archive v1.14.1 server | tar xf - -C "$work/history-old"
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
    hosted="$hosted" suite="$suite" out="$out" work="$work" qa="$qa" check="$check" deep="$deep" bash -euo pipefail <<'ISOLATED' 2>&1 | tee "$out/log.txt"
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
    if [[ $hosted == yes ]]; then
      # Only this hosted probe needs credential-free elevation. Keep the other gates unprivileged.
      sudo -n /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LANG=C.UTF-8 \
        /usr/bin/unshare --mount --net --propagation private /bin/bash "$check/cold_journey.sh" \
        "$(command -v python)" "$duration" | tar --no-same-owner -xf - -C "$out" || rc=1
    else
      echo "BLOCKED: cold journey requires a GitHub-hosted Linux runner with private mounts and distinct users" >&2
      rc=1
    fi
    attempt python "$check/gate.py" junit "$out/custody.xml"
    attempt python "$check/inputs.py" "$out"
    attempt python "$check/startup.py" "$out"
    attempt python "$check/history_upgrade.py" "$out" --previous "$work/history-old"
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
    # Keep the original 45 cases separately comparable. The download checks also block on any skip.
    mkdir -p "$out/downloads"
    export QA_METRICS_SHOTS="$out/downloads" QA_METRICS_JSON="$out/downloads/results.json"
    attempt python -m pytest "../$qa/metrics/browser_sort_export.py" --timeout=240 --tb=short -q --junitxml="$out/downloads/junit.xml"
    attempt python "../$check/gate.py" junit "$out/downloads/junit.xml"
    attempt python "../$check/gate.py" cases "$out/downloads/results.json"
    attempt python - "$out/downloads/results.json" <<'DOWNLOAD_IDS'
import json, sys
from pathlib import Path
ids = {r["id"] for r in json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))}
missing = {"DATA-030-1440", "DATA-030-390", "DATA-031", "DATA-032"} - ids
if missing:
    raise SystemExit("Missing download checks " + str(sorted(missing)))
DOWNLOAD_IDS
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
    attempt python "$check/history_browser.py" "$out/history"
    attempt python "$check/draft_browser.py" "$out/draft"
    attempt python "$check/context_401.py" "$out/poll"
    attempt python "$check/account_browser.py" "$out/switch"
    attempt python "$check/account_browser.py" "$out/logout" --logout-first
    cd client
    node_modules/.bin/vite build --config vite.harness.config.ts --outDir "$work/bundle"
    attempt python "../$check/web.py" "$work/bundle" "$out/browser"
    attempt python "../$check/gate.py" junit "$out/browser/harness.xml"
    cd ..
    opts=()
    if [[ "$deep" != true ]]; then opts+=(--quick); fi
    attempt python "$qa/ui/run.py" --bundle "$work/bundle" --output "$out/ui" "${opts[@]}"
    attempt python "$qa/ui/fixture_check.py" --bundle "$work/bundle" --output "$out/ui/diagnostics"
    attempt python "$check/agent_ui.py" --bundle "$work/bundle" --output "$out/agent-ui"
    attempt python "$check/gate.py" cases "$out/ui/cases.json"
    ;;
  *) exit 2 ;;
esac
exit "$rc"
ISOLATED
