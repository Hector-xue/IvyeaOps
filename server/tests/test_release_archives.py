"""Synthetic release fixtures. Never execute a file from the archives."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
from zipfile import ZipFile

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / ".github/verify_archives.py"
TAG = "v2.0.3"
MAC = "IvyeaOps.app/Contents/"


@pytest.fixture
def candidate(tmp_path):
    verify = runpy.run_path(str(SCRIPT))["verify"]
    source = tmp_path / "source"
    verify.__globals__["ROOT"] = source
    wheel = b"fixture"
    lock = f"my-wheel==1.0 --hash=sha256:{sha256(wheel).hexdigest()}\n"
    agent = json.dumps({"tag": "v1.3.5", "sha": "a" * 40})
    common = {"VERSION": TAG, "skills/example/SKILL.md": "# Example",
              "client/dist/index.html": '<script src="/assets/ui.js"></script>', "client/dist/assets/ui.js": "ui"}
    for guide in ("UPGRADE", "USAGE", "CONFIG", "INSTALL", "INTEGRATIONS", "lingxing-erp-guide", "windows-install"):
        common["docs/" + guide + ".md"] = "manual"
    for asset in ("ivyea-logo.png", "favicon.png", "favicon.ico"):
        common["client/public/" + asset] = asset
    generic = {**common, ".github/agent-release.json": agent, "agent/ivyea_agent/__init__.py": '__version__ = "1.3.5"'}
    for name in ("agent/pyproject.toml", "server/ivyeaops_asgi.py", "server/app/main.py", "scripts/install.sh",
                 "scripts/install.ps1", "scripts/start.sh", "scripts/windows_pip.py", "scripts/stage_runtime.py",
                 "Dockerfile", "docker-compose.yml"):
        generic[name] = "fixture"
    for target in ("windows", "linux", "macos", "agent-linux-amd64"):
        generic[f"server/locks/{target}-312.txt"] = lock
    for name, text in generic.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    generic["server/vendor/wheels/my_wheel-1.0-py3-none-any.whl"] = wheel
    generic["server/vendor/wheels/bootstrap/pip-1-py3-none-any.whl"] = b"pip"
    windows = {**common, "IvyeaOpsServer.exe": "exe", "_internal/python312.dll": "dll",
               "scripts/install-components.ps1": "component",
               "_internal/warehouse-browser/chromium-123/chrome-win/chrome.exe": "chromium"}
    mac = {"Resources/" + key: value for key, value in common.items()}
    mac.update({"MacOS/IvyeaOps": "exe", "Info.plist": "plist",
                "Resources/warehouse-browser/chromium-123/Chromium.app/Contents/MacOS/Chromium": "chromium"})
    packages = {"IvyeaOps": generic, "IvyeaOps-Windows-x64": windows, "IvyeaOps-macOS": mac}
    output = tmp_path / "verified"
    output.mkdir()

    def write():
        for base, files in packages.items():
            path = output / f"{base}.zip"
            with ZipFile(path, "w") as archive:
                for name, contents in files.items():
                    archive.writestr((MAC if base == "IvyeaOps-macOS" else "IvyeaOps/") + name, contents)
            shutil.copyfile(path, output / f"{base}-{TAG}.zip")

    return packages, write, output, verify


def test_sums_for_all_six_verified_zips(candidate):
    _, write, output, verify = candidate
    write()
    verify(output, TAG)
    sums = (output / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines()
    assert len(sums) == 6
    assert sums == [f"{sha256(archive.read_bytes()).hexdigest()}  {archive.name}"
                    for archive in sorted(output.glob("*.zip"))]


@pytest.mark.parametrize("base,member,replacement", [
    ("IvyeaOps", ".github/agent-release.json", "{}"),
    ("IvyeaOps", "agent/ivyea_agent/__init__.py", '__version__ = "1.3.4"'),
    ("IvyeaOps", "server/vendor/wheels/my_wheel-1.0-py3-none-any.whl", "changed"),
    ("IvyeaOps", "server/locks/linux-312.txt", "wrong"),
    ("IvyeaOps", "scripts/install.sh", None),
    ("IvyeaOps", "server/.env", "private"),
    ("IvyeaOps", "docs/qa-audit/sample.md", "unexpected"),
    ("IvyeaOps", "../other", "unsafe"),
    ("IvyeaOps-Windows-x64", "IvyeaOpsServer.exe", None),
    ("IvyeaOps-Windows-x64", "client/public/favicon.ico", None),
    ("IvyeaOps-Windows-x64", "client/public/ivyea-logo.png", "wrong logo"),
    ("IvyeaOps-macOS", "Resources/client/public/favicon.png", None),
    ("IvyeaOps-Windows-x64", "client/dist/assets/ui.js", "other"),
    ("IvyeaOps-Windows-x64", "_internal/warehouse-browser/chromium-123/chrome-win/chrome.exe", None),
    ("IvyeaOps-macOS", "Resources/skills/example/SKILL.md", None),
    ("IvyeaOps-macOS", "Resources/client/dist/assets/ui.js", None),
    ("IvyeaOps-macOS", "Resources/docs/USAGE.md", None),
    ("IvyeaOps-macOS", "Resources/VERSION", "dev"),
])
def test_no_manifest_for_incomplete_or_mismatched_packages(candidate, base, member, replacement):
    packages, write, output, verify = candidate
    if replacement is None:
        del packages[base][member]
    else:
        packages[base][member] = replacement
    write()
    with pytest.raises(ValueError):
        verify(output, TAG)
    assert not (output / "SHA256SUMS.txt").exists()


@pytest.mark.parametrize("fault", ["alias", "extra", "missing"])
def test_reject_wrong_archive_set(candidate, fault):
    _, write, output, verify = candidate
    write()
    archive = output / "IvyeaOps.zip"
    if fault == "missing":
        archive.unlink()
    elif fault == "extra":
        shutil.copyfile(archive, output / "other.zip")
    else:
        archive.write_bytes(b"changed")
    with pytest.raises(ValueError):
        verify(output, TAG)
    assert not (output / "SHA256SUMS.txt").exists()
