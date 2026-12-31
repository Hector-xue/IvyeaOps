"""Validate the release ZIPs without extracting or running their contents.

Run after the workflow's CRC check. Only verified archives enter SHA256SUMS.txt.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASES = ("IvyeaOps", "IvyeaOps-Windows-x64", "IvyeaOps-macOS")
APP = "IvyeaOps.app/Contents/"
MANUALS = ("UPGRADE", "USAGE", "CONFIG", "INSTALL", "INTEGRATIONS", "lingxing-erp-guide", "windows-install")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(stream):
    value = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(chunk)
    return value.hexdigest()


def members(archive, mac):
    entries = {}
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        path = name.rstrip("/").split("/")
        require(not {"", ".", ".."}.intersection(path) and ":" not in path[0], "Unsafe ZIP path")
        if mac and path[0] == "__MACOSX":
            continue
        require(path[0] == ("IvyeaOps.app" if mac else "IvyeaOps"), "Unexpected archive root")
        require(not {".git", ".env"}.intersection(path), "Private configuration in archive")
        if name.endswith("/"):
            continue
        require(name not in entries and not info.flag_bits & 1, "Duplicate or encrypted ZIP member")
        entries[name] = info
    return entries


def check_wheels(archive, files, lock):
    prefix = "IvyeaOps/server/vendor/wheels/"
    wheels = {name[len(prefix):]: info for name, info in files.items()
              if name.startswith(prefix) and name.endswith(".whl") and info.file_size}
    bootstrap = [name for name in wheels if name.startswith("bootstrap/pip-")]
    require(len(bootstrap) == 1, "Missing pip bootstrap")
    wheels.pop(bootstrap[0])
    expected = {}
    for line in lock.decode("ascii").splitlines():
        pin, *hashes = line.split()
        expected[pin] = {value.split(":", 1)[1] for value in hashes}
    for name, info in wheels.items():
        package, version, _ = name.split("-", 2)
        pin = re.sub(r"[-_.]+", "-", package.lower()) + "==" + version
        with archive.open(info) as wheel:
            require(digest(wheel) in expected.pop(pin, ()), f"Unexpected or changed wheel {name}")
    require(not expected, "Missing locked Windows wheels")


def verify_layout(archive, base, tag):
    mac = base == "IvyeaOps-macOS"
    root = APP + "Resources/" if mac else "IvyeaOps/"
    files = members(archive, mac)
    for folder in ("data/", "server/data/", "docs/qa-audit/"):
        require(not any(name.startswith(root + folder) for name in files), "Runtime data or QA archive")

    def need(name):
        info = files.get(name)
        require(info and info.file_size > 0 and not stat.S_ISLNK(info.external_attr >> 16), f"Missing {name}")
        return info

    def read(name):
        info = need(root + name)
        require(info.file_size <= 1024 ** 2, f"Oversized metadata {name}")
        return archive.read(info)

    require(read("VERSION").decode("ascii").strip() == tag, f"{base} version mismatch")
    for guide in MANUALS:
        need(root + "docs/" + guide + ".md")
    skills = sorted((ROOT / "skills").rglob("SKILL.md"))
    require(skills, "Missing source skills")
    for skill in skills:
        need(root + skill.relative_to(ROOT).as_posix())

    html = read("client/dist/index.html").decode("utf-8")
    refs = re.findall(r"""(?:src|href)=["']/?(assets/[^"'?#]+)""", html)
    require(any(ref.endswith(".js") for ref in refs), f"{base} has no built client")
    for ref in refs:
        need(root + "client/dist/" + ref)

    if base == "IvyeaOps":
        for name in ("agent/pyproject.toml", "server/ivyeaops_asgi.py", "server/app/main.py",
                     "scripts/install.sh", "scripts/install.ps1", "scripts/windows_pip.py",
                     "scripts/stage_runtime.py", "scripts/start.sh", "Dockerfile", "docker-compose.yml"):
            need(root + name)
        lock = json.loads((ROOT / ".github/agent-release.json").read_bytes())
        require(json.loads(read(".github/agent-release.json")) == lock, "Agent lock mismatch")
        version = re.search(r'^__version__\s*=\s*"([^"]+)"', read("agent/ivyea_agent/__init__.py").decode(), re.M)
        require(version and "v" + version[1] == lock["tag"], "Agent package version mismatch")
        for target in ("windows", "linux", "macos", "agent-linux-amd64"):
            rel = f"server/locks/{target}-312.txt"
            require(read(rel) == (ROOT / rel).read_bytes(), f"Changed lock {target}")
        check_wheels(archive, files, read("server/locks/windows-312.txt"))
    else:
        for asset in ("ivyea-logo.png", "favicon.png", "favicon.ico"):
            name = "client/public/" + asset
            require(read(name) == (ROOT / name).read_bytes(), f"{base} changed {name}")
        if mac:
            need(APP + "MacOS/IvyeaOps")
            need(APP + "Info.plist")
            browser = root + "warehouse-browser/chromium-"
        else:
            need(root + "IvyeaOpsServer.exe")
            need(root + "_internal/python312.dll")
            need(root + "scripts/install-components.ps1")
            browser = root + "_internal/warehouse-browser/chromium-"
        binaries = [name for name in files if name.startswith(browser) and (
            "/Contents/MacOS/" in name if mac else name.endswith("/chrome.exe"))]
        require(binaries, f"{base} has no packaged Chromium")
        for name in binaries:
            need(name)

    client = {}
    prefix = root + "client/dist/"
    for name, info in files.items():
        if name.startswith(prefix + "assets/") or name == prefix + "index.html":
            with archive.open(info) as stream:
                client[name[len(prefix):]] = digest(stream)
    return client


def verify(folder, tag):
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag), "Invalid release tag")
    require((ROOT / "VERSION").read_text(encoding="ascii").strip() == tag, "Source version mismatch")
    expected = {base + suffix + ".zip" for base in BASES for suffix in ("", "-" + tag)}
    require({f.relative_to(folder).as_posix() for f in folder.rglob("*.zip")} == expected, "Expected six archives")
    checksums = {}
    client = None
    for base in BASES:
        stable, numbered = base + ".zip", f"{base}-{tag}.zip"
        for name in (stable, numbered):
            path = folder / name
            require(path.is_file() and not path.is_symlink(), f"Invalid archive {name}")
            with path.open("rb") as stream:
                checksums[name] = digest(stream)
        require(checksums[stable] == checksums[numbered], f"Different archive aliases for {base}")
        with zipfile.ZipFile(folder / numbered) as archive:
            assets = verify_layout(archive, base, tag)
            require(client is None or client == assets, f"Different frontend in {base}")
            client = assets
    with (folder / "SHA256SUMS.txt").open("x", encoding="ascii", newline="\n") as output:
        for name, checksum in sorted(checksums.items()):
            output.write(f"{checksum}  {name}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    verify(args.directory, args.tag)
