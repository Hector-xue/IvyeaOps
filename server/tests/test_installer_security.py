"""DEP-02. Installation tools and Ubuntu floors stay separate from app locks."""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "scripts/windows_pip.py"


def test_windows_pip_is_ready_before_application_wheels():
    source = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8-sig")
    locked = source[source.index("if ($Locked) {"):source.index("windows-312.txt")]
    for option in ("--mirror", "--offline", "windows_pip.py", "--install"):
        assert option in locked
    first = locked.index("windows_pip.py")
    last = locked.index("-m pip install")
    assert "if ($LASTEXITCODE -ne 0) { Write-Fail " in locked[first:last]
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "windows_pip.py --bundle server/vendor/wheels/bootstrap" in release
    assert "pip==" not in (ROOT / "server/locks/windows-312.txt").read_text()


def test_windows_component_install_checks_pip_before_first_use():
    component = (ROOT / "scripts/install-components.ps1").read_text(encoding="utf-8-sig")
    start = component.index("windows_pip.py")
    assert "IvyeaOpsServer.exe" in component[:start]
    assert "if ($LASTEXITCODE -ne 0)" in component[start:component.index("-m pip install")]
    assert "--component" in component[start:component.index("-m pip install")]
    verify = runpy.run_path(str(HELPER))["current_enough"]
    assert not verify("25.0.1")
    assert not verify("26.1.2")
    assert not verify("26.3.1rc1")
    assert verify("26.3.1") and verify("27.0")


def test_windows_pip_ignores_index_on_missing_or_corrupt_bundle(tmp_path, monkeypatch):
    mod = runpy.run_path(str(HELPER))
    read = mod["read_wheel"]
    monkeypatch.setitem(read.__globals__, "urlopen", lambda *a, **kw: pytest.fail("used network"))
    with pytest.raises(FileNotFoundError):
        read(tmp_path, False)
    wheel = tmp_path / mod["WHEEL"]
    wheel.write_bytes(b"substitution")
    with pytest.raises(ValueError, match="checksum"):
        read(tmp_path, False)
    with pytest.raises(ValueError, match="virtual environment"):
        mod["install"](tmp_path, tmp_path, False)


@pytest.mark.parametrize("mirror", [False, True])
def test_windows_pip_verified_source_and_offline_install(tmp_path, monkeypatch, mirror):
    mod = runpy.run_path(str(HELPER))
    assert mod["VERSION"] == "26.3.1"
    assert mod["HASHES"] == {"5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"}
    scope = mod["read_wheel"].__globals__
    data = b"test wheel"
    urls = []

    def fetch(url, timeout):
        urls.append(url)
        assert timeout > 0
        return BytesIO(data)

    monkeypatch.setitem(scope, "urlopen", fetch)
    with pytest.raises(ValueError, match="checksum"):
        mod["read_wheel"](None, mirror)
    host = "pypi.tuna.tsinghua.edu.cn" if mirror else "files.pythonhosted.org"
    assert urls[0].startswith(f"https://{host}/packages/")
    assert urls[0].endswith("/pip-26.3.1-py3-none-any.whl")
    monkeypatch.setitem(scope, "HASHES", {hashlib.sha256(data).hexdigest()})
    (tmp_path / mod["WHEEL"]).write_bytes(mod["read_wheel"](None, mirror))
    calls = []

    def run(args, **kwargs):
        assert kwargs["check"]
        if not calls:
            assert kwargs["env"]["PIP_CONFIG_FILE"] == os.devnull
            assert Path(args[-1]).read_bytes() == data
            assert args[3] == mod["STAGING"]["BOOTSTRAP"]
            assert {"--isolated", "--no-index", "--no-deps", "--force-reinstall"} <= set(args)
        calls.append(args)

    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(subprocess, "run", run)
    mod["install"](tmp_path, tmp_path, False)
    assert len(calls) == 2 and calls[-1][-1] == mod["VERSION"]
    assert not Path(calls[0][-1]).exists()
    assert len(urls) == 2


def test_container_targeted_noble_floors_and_no_bulk_upgrade():
    recipe = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert recipe.count("FROM ubuntu:24.04") == 3
    runtime = recipe.rsplit("FROM ubuntu:24.04", 1)[1]
    packages = runtime.split("apt-get install -y --no-install-recommends", 1)[1].split(";", 1)[0].split()
    assert {"dpkg", "perl-base", "libc6", "libc-bin", "login", "passwd", "libcryptsetup12", "libsqlite3-0"} <= set(packages)
    for name, floor in (("dpkg", "1.22.6ubuntu6.7"), ("perl-base", "5.38.2-3.2ubuntu0.9"),
                        ("libc6", "2.39-0ubuntu8.14"), ("libc-bin", "2.39-0ubuntu8.14"),
                        ("libxml2", "2.9.14+dfsg-1.3ubuntu3.10"), ("python3.12", "3.12.3-1ubuntu0.19"),
                        ("login", "1:4.13+dfsg1-4ubuntu3.4"), ("passwd", "1:4.13+dfsg1-4ubuntu3.4"),
                        ("google-chrome-stable", "159.0.8154.112"),
                        ("libcryptsetup12", "2:2.7.0-1ubuntu4.4"),
                        ("libsqlite3-0", "3.45.1-1ubuntu2.15"), ("libexpat1", "2.6.1-2ubuntu0.10")):
        assert f"check_floor {name} {floor};" in runtime
    assert "dpkg --compare-versions" in recipe
    assert "apt-get upgrade" not in recipe and "dist-upgrade" not in recipe


def test_container_build_tool_is_verified_before_dependency_resolution():
    recipe = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    build = recipe.index("AS python-build")
    install = recipe.index("windows_pip.py --install /opt/build-tools")
    deps = recipe.index("pip --python /opt/ivyea/bin/python install --no-cache-dir")
    copy = recipe.index("COPY --from=python-build /opt/ivyea /opt/ivyea")
    assert build < install < deps < copy < recipe.index("dependency_contract.py --installed linux")
    assert 'ENV PATH="/opt/ivyea/bin:${PATH}"' in recipe[copy:]
    assert "pip --python /opt/ivyea/bin/python check" in recipe[copy:]
    assert recipe[copy:].count("source=/opt/build-tools,target=/opt/build-tools,ro") == 2
    assert '("pip","setuptools","wheel")' in recipe[copy:]
    assert "dependency_contract.py --installed linux --container" in recipe[copy:]
    assert "python3.12 -IB -m venv --without-pip /opt/ivyea" in recipe[:install]
    assert "python3.12 -IB -m venv --without-pip /opt/build-tools" in recipe[:install]


def test_ubuntu_comparison_isolates_signing_tools_and_preserves_the_service():
    helper = runpy.run_path(str(ROOT / "docs/qa-audit/checks/noble_candidate.py"))
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    variant = helper["generate"](dockerfile)
    keys, builder, runtime = variant.split("FROM ubuntu:24.04")[1:]
    assert "gpg gpg-agent" in keys and "--export " + helper["KEY"] in keys
    assert "python3.12-venv" in builder and "gpg-agent" not in runtime
    assert "signed-by=/etc/apt/keyrings/browser.gpg" in runtime
    assert "2.9.14+dfsg-1.3ubuntu3.10" in runtime and "google-chrome-stable" in runtime
    assert helper["separate_installer"](variant) == dockerfile
    assert "playwright install --with-deps --no-shell chromium" in runtime
    assert runtime.split("COPY --from=python-build")[1] == dockerfile.split("COPY --from=python-build")[1]


def test_service_rejects_runtime_mutations(monkeypatch):
    from app.services import ivyea_agent_service as service

    recipe = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ENV IVYEA_OPS_IMMUTABLE_IMAGE=1" in recipe
    assert "USER 21073:21073" in recipe and "chmod 0600" in recipe
    for pattern in ("ImageMath.py", "ImageMath*.pyc", "_imagingmath*.so"):
        assert pattern in recipe
    monkeypatch.setenv("IVYEA_OPS_IMMUTABLE_IMAGE", "1")
    monkeypatch.setattr(service, "_find_ivyea_cli", lambda: pytest.fail("queried mutable installer"))
    monkeypatch.setattr(service, "_agent_is_editable", lambda: pytest.fail("entered upgrade path"))
    service.maybe_sync_agent_on_upgrade()
    result = service.upgrade_agent()
    assert not result["ok"] and result["bundled"] and "镜像" in result["error"]
