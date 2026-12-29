"""Check the bundled Agent at its Git origin and the entire installed dependency set."""
import hashlib
from importlib import metadata
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request

from packaging.utils import canonicalize_name
from packaging.version import Version

from agent_release import REPO, URL, check_install, pair
from dependency_risk import python_findings, verify_pillow

AGENT = "ivyea-agent"
# The documented OSV commit query control must also return its known advisory.
# https://google.github.io/osv.dev/post-v1-querybatch/
CONTROL = "6879efc2c1596d11a6a6ad296f80063b558d5e0f"


def files(root):
    result = {}
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Missing or redirected Agent source")
    for path in root.rglob("*"):
        if path.is_symlink() or path.suffix in {".so", ".pyd", ".pyc"}:
            raise ValueError("Unexpected executable or link in Agent source")
        if path.is_file():
            result[path.relative_to(root)] = hashlib.sha256(path.read_bytes()).digest()
    if Path("__init__.py") not in result:
        raise ValueError("Missing Agent package")
    return result


def compare(expected, actual):
    reference = files(expected)
    observed = files(actual)
    if reference != observed:
        changed = [p for p in reference.keys() | observed.keys() if reference.get(p) != observed.get(p)]
        raise ValueError(f"Agent package differs from source in {len(changed)} files")
    return len(reference)


def request(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    query = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(query, timeout=40) as response:
        if (response.status != 200 or response.url != url or response.headers.get_content_type() != "application/json"
                or 'rel="next"' in response.headers.get("Link", "")):
            raise ValueError("Unverified or incomplete advisory response")
        return json.load(response)


def advisories(sha, fetch=request):
    # No credentials or private coordinates. Reject a hit even if its applicability is unresolved.
    repo = f"https://api.github.com/repos/{REPO}"
    github = fetch(repo + "/security-advisories?state=published&per_page=100")
    osv = fetch("https://api.osv.dev/v1/querybatch", {"queries": [{"commit": sha}, {"commit": CONTROL}]})
    if github != []:
        raise ValueError("Review Agent repository advisories before continuing")
    if not isinstance(osv, dict) or set(osv) != {"results"} or not isinstance(osv["results"], list):
        raise ValueError("Invalid OSV response")
    result, control = osv["results"]
    if (not isinstance(control, dict) or set(control) != {"vulns"}
            or not any(row["id"] == "OSV-2020-484" for row in control["vulns"])):
        raise ValueError("Missing OSV positive control")
    if result not in ({}, {"vulns": []}):
        raise ValueError("Agent OSV commit advisory or incomplete response")
    print("GitHub published repository advisories and OSV commit query clean, positive control matched", sha)


def verify(site):
    tag, sha = pair()
    dist, = [d for d in metadata.distributions(path=[str(site)])
             if canonicalize_name(d.name) == AGENT]
    check_install(tag, sha, dist.version, json.loads(dist.read_text("direct_url.json") or "{}"))
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", "--branch", tag, URL, folder],
                       check=True, timeout=120)
        head = subprocess.check_output(["git", "-C", folder, "rev-parse", "HEAD"], text=True).strip()
        if head != sha:
            raise ValueError("Agent tag moved")
        count = compare(Path(folder) / "ivyea_agent", site / "ivyea_agent")
    print("Verified Agent package files", count, tag, sha)
    advisories(sha)
    return dist.version


def locked(version):
    expected = {AGENT: Version(version)}
    for filename in ("linux-312.txt", "agent-linux-amd64-312.txt"):
        for line in (Path("server/locks") / filename).read_text(encoding="utf8").splitlines():
            name, pin = line.split("==")
            key = canonicalize_name(name, validate=True)
            if key in expected:
                raise ValueError("Duplicate distribution pin: " + key)
            expected[key] = Version(pin)
    if len(expected) < 45 or not {"pillow", "playwright", "imageio-ffmpeg"} <= expected.keys():
        raise ValueError("Required runtime locks missing")
    return expected


def coverage(installed, rows, agent_version, status=0):
    expected = locked(agent_version)
    actual = {}
    for dist in installed:
        name = canonicalize_name(dist.name, validate=True)
        if name in actual or (name != AGENT and dist.read_text("direct_url.json") is not None):
            raise ValueError("Duplicate or unexpected distribution origin: " + name)
        actual[name] = Version(dist.version)
    if actual != expected or {"pip", "setuptools", "wheel"}.intersection(actual):
        raise ValueError("Unexpected installed packages: " + str(sorted(actual.items() ^ expected.items())))
    audited = {}
    registry = []
    for row in rows:
        name = canonicalize_name(row["name"], validate=True)
        if name in audited:
            raise ValueError("Duplicate scanner result: " + name)
        if row.get("skip_reason"):
            # The only non-registry source is audited against its actual origin before this call.
            detail = f"Dependency not found on PyPI and could not be audited: {AGENT} ({agent_version})"
            if name != AGENT or row != {"name": AGENT, "skip_reason": detail}:
                raise ValueError("Distribution missed by scanner: " + name)
            audited[name] = Version(agent_version)
            print("PyPI has no distribution for", name, agent_version, "verified independently at Git origin")
            continue
        audited[name] = Version(row["version"])
        if not isinstance(row.get("vulns"), list):
            raise ValueError("No advisory outcome: " + name)
        registry.append(row)
    print("Locked", len(expected), "installed", len(actual), "audited by source", len(audited))
    if actual != audited:
        raise ValueError("Uncovered runtime distributions")
    findings = python_findings(registry, status)
    if findings:
        verify_pillow()


if __name__ == "__main__":
    source = Path(sys.argv[1])
    version = verify(source)
    if len(sys.argv) != 2:
        if len(sys.argv) != 4:
            raise SystemExit("Require both pip-audit report and exit status")
        packages = json.loads(Path(sys.argv[2]).read_text(encoding="utf8"))["dependencies"]
        coverage(metadata.distributions(path=[str(source)]), packages, version, int(sys.argv[3]))
