#!/usr/bin/env bash
# Use an ephemeral hosted runner. Never mount a workstation, its .env or a database.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true && test "${RUNNER_ENVIRONMENT:-}" = github-hosted || exit 2
test ! -e .env && test ! -e server/.env || exit 2
[[ "$1" =~ ^v[0-9]+[.][0-9]+[.][0-9]+$ ]] || exit 2
image=ops-test-"$GITHUB_RUN_ID"-"$GITHUB_RUN_ATTEMPT"
[[ -z "${2:-}" || "$2" =~ ^[0-9a-f]{40}$ ]] || exit 2
docker build -t "$image" --build-arg IVYEA_AGENT_REF="$1" --build-arg IVYEA_AGENT_SHA="${2:-}" .
vol=$(docker volume create)
ctl=$(docker volume create)
cid=
cleanup() {
    if [[ -n $cid ]]; then docker container rm -f "$cid"; fi
    docker volume rm "$vol" "$ctl"
}
trap cleanup EXIT
export ADMIN_PASSWORD
ADMIN_PASSWORD=$(openssl rand -hex 24)
echo "::add-mask::$ADMIN_PASSWORD"
for stage in create restore; do
    cid=$(docker run -d --network none -e ADMIN_PASSWORD -e IVYEA_OPS_SKIP_STARTUP_TASKS=1 -e IVYEA_AGENT_AUTO_START=0 -v "$vol:/app/data" -v "$ctl:/app/control" "$image")
    docker exec -i "$cid" python - "$stage" <<'PY'
import httpx, time, os, sys
with httpx.Client(base_url="http://127.0.0.1", trust_env=False,timeout=10) as c:
    for _ in range(90):
        try:
            if c.get("/api/health").json()["service"]=="IvyeaOps":
                break
        except (httpx.HTTPError,KeyError,ValueError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("app and proxy not ready")
    assert "/assets/" in c.get("/").text
    assert c.get("/api/auth/me").status_code==401
    assert c.post("/api/auth/login",json=dict(username="admin",password=os.environ["ADMIN_PASSWORD"])).json()["role"]=="admin"
    url="/api/playbook/history"
    if sys.argv[1]=="create":
        body=dict(id="qa-container",ts=1700000000000,mode="keyword",query="lamp",marketplace="US",report="灯具 QA")
        assert c.post(url,json=body).json()["id"]==body["id"]
    rows=c.get(url).json()
    assert len(rows)==1 and rows[0]["report"]=="灯具 QA"
    print(sys.argv[1],"login, API and report readback OK")
PY
    docker stop "$cid"
    docker container rm "$cid"
    cid=
done
