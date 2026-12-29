#!/usr/bin/env bash
# Use an ephemeral hosted runner. Never mount a workstation, its .env or a database.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true && test "${RUNNER_ENVIRONMENT:-}" = github-hosted || exit 2
test ! -e .env && test ! -e server/.env || exit 2
[[ "$1" =~ ^v[0-9]+[.][0-9]+[.][0-9]+$ ]] || exit 2
image=ops-test-"$GITHUB_RUN_ID"-"$GITHUB_RUN_ATTEMPT"
[[ -z "${2:-}" || "$2" =~ ^[0-9a-f]{40}$ ]] || exit 2
docker build --pull -t "$image" --build-arg IVYEA_AGENT_REF="$1" --build-arg IVYEA_AGENT_SHA="${2:-}" .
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
    from pathlib import Path
    assert c.get("/api/health").json()["version"] == Path("/app/VERSION").read_text().strip()
    assert Path("/app/docs/UPGRADE.md").is_file() and any(Path("/app/skills").rglob("SKILL.md"))
    assert "/assets/" in c.get("/").text
    assert c.get("/api/auth/me").status_code==401
    assert c.post("/api/auth/login",json=dict(username="admin",password=os.environ["ADMIN_PASSWORD"])).json()["role"]=="admin"
    snapshot = c.get("/api/monitor/snapshot").raise_for_status().json()
    assert snapshot["disk_scope"] == "container" and not snapshot["disk_scan_failed"]
    assert snapshot["disks"][0] == snapshot["disk"] and snapshot["disk"]["total"] > 0
    assert snapshot["disk"]["total_hardware"] is None
    assert len({v["mount"] for v in snapshot["disks"]}) == len(snapshot["disks"])
    print("Container mounts", [(v["mount"], v["status"]) for v in snapshot["disks"]])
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

# Same image and default production UID. Exercise the permissions on disk with
# an empty network namespace. No secrets, privileged user or host file mounts.
docker run --rm -i --pull=never --network none --entrypoint python "$image" -IB - <<'PY'
import hashlib, importlib, importlib.util, os, pathlib, subprocess, sys
from playwright.sync_api import sync_playwright
from lxml import etree

assert os.getuid() == os.getgid() == 21073 and sys.prefix == "/opt/ivyea"
assert os.environ["IVYEA_OPS_IMMUTABLE_IMAGE"] == "1"
for name in ("pip", "setuptools", "wheel"):
    assert importlib.util.find_spec(name) is None
for root in ("/opt/ivyea", "/usr/lib", "/usr/local/lib"):
    assert not list(pathlib.Path(root).rglob("package_index.py*"))
for name in ("PIL.ImageMath", "PIL._imagingmath"):
    module = pathlib.Path(importlib.util.find_spec(name).origin)
    assert module.is_file() and not os.access(module, os.R_OK)
    try:
        importlib.import_module(name)
    except (ImportError, PermissionError):
        print(name, "denied to service UID")
    else:
        raise AssertionError("ImageMath available to service UID")
print("lxml embedded XML library", etree.LIBXML_VERSION, "compiled", etree.LIBXML_COMPILED_VERSION)
print(subprocess.check_output(["dpkg-query", "-W", "libxml2", "python3.12", "google-chrome-stable"], text=True))
site = pathlib.Path("/opt/ivyea/lib/python3.12/site-packages")
for pattern, expected, flag in (
    ("playwright/driver/node", "6ed25b3b5f44fc7cc4802bd4e71535b0a55a0b693f4d60c7f134b0ee06042a33", "--version"),
    ("imageio_ffmpeg/binaries/ffmpeg-*", "0d709a0bed1a43f24cd2c420878c63afea4580671b6949ad19ed124572f3bc3d", "-version"),
):
    binary, = site.glob(pattern)
    with binary.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    print(binary.name, actual, subprocess.check_output([binary, flag], timeout=15, text=True).splitlines()[0])
    assert actual == expected, "embedded executable differs from reviewed Linux amd64 pair"

with sync_playwright() as api:
    browser = api.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
    page = browser.new_page()
    page.set_content("<title>offline</title>")
    assert page.title() == "offline"
    print("Browser local page", browser.version)
    browser.close()
PY
docker run --rm -i --pull=never --network none --entrypoint python "$image" -B - < docs/qa-audit/checks/image_surface.py
