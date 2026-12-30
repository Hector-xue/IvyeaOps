"""Apply the recorded risk review to complete scanner output. No advisory is hidden."""
from __future__ import annotations

from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
PILLOW = "13.0.0"
CVE = "CVE-2026-137940"
GHSA = "GHSA-rr9w-vmjp-9cg9"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def get_json(url):
    with urllib.request.urlopen(url, timeout=40) as response:
        require(response.status == 200 and response.url == url
                and response.headers.get_content_type() == "application/json", "Incomplete upstream metadata")
        return json.load(response)


def verify_pillow(fetch=get_json):
    advisory = fetch(f"https://api.github.com/advisories/{GHSA}")
    release = fetch("https://pypi.org/pypi/pillow/json")
    require(advisory["cve_id"] == CVE and advisory["ghsa_id"] == GHSA
            and advisory["severity"] == "medium" and advisory["withdrawn_at"] is None,
            "Review changed Pillow advisory")
    package, = advisory["vulnerabilities"]
    require(package["package"] == {"ecosystem": "pip", "name": "pillow"}
            and package["vulnerable_version_range"] == "<= 13.0.0"
            and package["first_patched_version"] is None and release["info"]["version"] == PILLOW,
            "Review a new Pillow release, fix or changed affected range")
    print(f"::warning::{CVE} remains open in Pillow {PILLOW}. No released fix. "
          "Inspect the native image path checks and container module restrictions.")


def canonical(name):
    require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name),
            "Malformed distribution name")
    return re.sub(r"[-_.]+", "-", name).lower()


def python_findings(rows, status):
    findings = []
    for row in rows:
        require(isinstance(row.get("vulns"), list), "Missing scanner outcome")
        for issue in row["vulns"]:
            findings.append((canonical(row["name"]), row["version"], issue["id"]))
            require(issue.get("fix_versions") == [] and issue.get("aliases") == [GHSA]
                    and issue.get("severity", "MEDIUM") in ("MEDIUM", "medium"),
                    "New, changed or fixable Python advisory")
    # pip-audit returns 1 for confirmed findings. Any other combination is a scanner failure.
    require(status == int(bool(findings)), "pip-audit status inconsistent with findings")
    require(not findings or findings == [("pillow", PILLOW, CVE)], "Unreviewed dependency risk")
    return [identifier for _, _, identifier in findings]


def lock(platform):
    pins = {}
    for line in (ROOT / "server/locks" / f"{platform}-312.txt").read_text(encoding="utf8").splitlines():
        name, version = line.split()[0].split("==")
        key = canonical(name)
        require(key not in pins, "Duplicate lock entry")
        pins[key] = version
    require("pillow" in pins and len(pins) >= 44, "Incomplete dependency lock")
    return pins


def dependencies(out, inspect_pillow=verify_pillow):
    def read(name):
        return json.loads((out / f"{name}.json").read_text(encoding="utf8"))

    npm = read("npm")
    require(npm["vulnerabilities"] == {} and npm["metadata"]["vulnerabilities"]["total"] == 0
            and "error" not in npm, "Review npm findings or incomplete npm scan")
    identifiers = []
    for name in ("pip", "linux", "macos", "windows"):
        data = read(name)
        rows = data["dependencies"]
        pinned = name != "pip"
        expected = lock(name if pinned else "linux")
        observed = {}
        for row in rows:
            key = canonical(row["name"])
            require(key not in observed and not row.get("skip_reason") and row.get("version"),
                    "Skipped, duplicate or incomplete dependency record")
            observed[key] = row["version"]
        require(expected.keys() == observed.keys() and (not pinned or expected == observed),
                "Scan differs from required package set: " + name)
        status = int((out / f"{name}.exit").read_text(encoding="ascii"))
        warnings = python_findings(rows, status)
        require(observed["pillow"] != PILLOW or warnings == [CVE], "Missing known Pillow finding")
        print(name, "packages", len(rows), "pip-audit exit", status, "advisories", warnings)
        identifiers.extend(warnings)
    if identifiers:
        inspect_pillow()
    result = {"schema": 1, "blocked": 0, "warnings": len(identifiers), "ids": sorted(set(identifiers))}
    (out / "risk.json").write_text(json.dumps(result), encoding="utf8")


def reviewed_os():
    # Noble runtime review 52488821680, revised for 52674810330 (USN-9927-1 and USN-9934-1).
    # An affected scanner row is retained even when the distro has already shipped the fix.
    with Path(__file__).with_name("noble_reviewed.csv").open(encoding="utf8", newline="") as stream:
        rows = csv.reader(stream)
        require(next(rows) == ["package", "version", "advisory", "severity"], "Unknown review format")
        reviewed = {tuple(row) for row in rows}
    require(reviewed and all(level in ("LOW", "MEDIUM") and re.fullmatch(r"CVE-\d{4}-\d+", identifier)
                             for _, _, identifier, level in reviewed), "Invalid Noble review")
    return reviewed


def image(report, digest, inspect_pillow=verify_pillow):
    meta = report["Metadata"]
    require(meta["ImageID"] == digest and meta["OS"]["Family"] == "ubuntu"
            and meta["OS"]["Name"] == "24.04" and not meta["OS"].get("EOSL"),
            "Unexpected, unsupported or mismatched image")
    reviewed = reviewed_os()
    packages, os_names, lang_names, os_packages = set(), set(), set(), set()
    hits, blocked = set(), set()
    pillow = False
    for result in report["Results"]:
        kind = result.get("Class")
        for pkg in result.get("Packages", []):
            packages.add((pkg["Name"], pkg["Version"]))
            if kind == "os-pkgs":
                name = pkg["Name"].split(":")[0]
                os_names.add(name)
                # Trivy splits dpkg inventory fields but reports a complete InstalledVersion.
                version = pkg["Version"]
                if pkg.get("Release"):
                    version += "-" + pkg["Release"]
                if pkg.get("Epoch"):
                    version = f"{pkg['Epoch']}:{version}"
                os_packages.add((name, version))
            elif kind == "lang-pkgs":
                lang_names.add(re.sub(r"[-_.]+", "-", pkg["Name"]).lower())
        for issue in result.get("Vulnerabilities", []):
            key = (issue["PkgName"], issue["InstalledVersion"], issue["VulnerabilityID"], issue["Severity"])
            fix, status = issue.get("FixedVersion"), issue.get("Status")
            row = (*key, fix or "-", status or "-")
            hits.add(row)
            if status != "affected" or fix not in (None, "") or key[3] not in ("LOW", "MEDIUM"):
                blocked.add(row)
            elif kind == "os-pkgs" and key in reviewed and key[:2] in os_packages:
                continue
            elif kind == "lang-pkgs" and key == ("pillow", PILLOW, CVE, "MEDIUM"):
                pillow = True
            else:
                blocked.add(row)
    print("components", len(packages), "findings", len(hits), dict(Counter(row[3] for row in hits)))
    print("unique advisories", len({row[2] for row in hits}), "with listed fix", sum(row[4] != "-" for row in hits))
    for row in sorted(hits):
        print("triage", *row, "BLOCK" if row in blocked else "WARN")
    missing_os = {"libcryptsetup12", "libxml2", "libsqlite3-0", "libexpat1", "python3.12", "google-chrome-stable",
                  "login", "passwd", "dpkg", "perl-base", "libc6", "libc-bin"} - os_names
    missing_python = {"ivyea-agent", "pillow", "playwright", "cryptography", "imageio-ffmpeg"} - lang_names
    print("Missing OS packages", sorted(missing_os), "missing Python packages", sorted(missing_python))
    require(not missing_os and not missing_python and len(packages) >= 300, "Missing scan coverage")
    require(not blocked, "New, changed, fixable or unclassified image risk")
    require(("pillow", PILLOW) not in packages or pillow, "Missing known image finding")
    if pillow:
        inspect_pillow()
    if hits:
        print(f"::warning::{len(hits)} reviewed image matches remain open without listed fixes. See triage rows.")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "dependencies":
        dependencies(Path(sys.argv[2]))
    elif len(sys.argv) == 4 and sys.argv[1] == "image":
        image(json.loads(Path(sys.argv[2]).read_text(encoding="utf8")), sys.argv[3])
    else:
        raise SystemExit("Expected dependencies DIRECTORY or image REPORT IMAGE_ID")
