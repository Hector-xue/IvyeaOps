"""Local delivery boundary regressions."""
from pathlib import Path
import zipfile

import pytest

from app.core import backup
from app.core.errors import ServiceError
from app.services.data_gateway import cache, member, routing, views

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("source", ["web:sellersprite", "web:helium10"])
def test_preview_rechecks_after_cache_hit(monkeypatch, source):
    grant = {"rev": "old"}
    monkeypatch.setattr(member, "permission", lambda _: grant)
    monkeypatch.setattr(cache, "schedule", lambda: {routing.ASIN: 1})

    def switched(*args):
        grant.update(rev="new")
        return {"data": {"price": 123}}, 100

    monkeypatch.setattr(cache, "get", switched)
    with pytest.raises(ServiceError):
        views.Preview(source, routing.ASIN).read("B000000012", "US")


def test_desktop_bootstrap_receipt_never_in_backup(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "IvyeaOps 登录信息.txt"
    path.write_text("SYNTHETIC-LOCAL")
    (data / "ordinary.txt").write_text("real file")
    with zipfile.ZipFile(backup.create(data_dir=data, include_media=True)) as z:
        assert any(n.endswith("ordinary.txt") for n in z.namelist())
        assert not any(n.endswith(path.name) for n in z.namelist())
    assert path.read_text() == "SYNTHETIC-LOCAL"


def test_desktop_private_login_and_scoped_stop():
    for rel in ("server/ivyeaops_server.py", "scripts/install-exe.ps1"):
        assert "IvyeaOps 登录信息.txt" not in (ROOT / rel).read_text(encoding="utf-8-sig")
    stop = (ROOT / "scripts/stop-hidden.ps1").read_text().lower()
    assert all(term not in stop for term in ("taskkill", "get-nettcpconnection", "stop-process"))
    assert "$_.path -eq $server" in stop and "$item.path -eq $python" in stop
    for file in ("deploy/systemd/ivyea-ops.service.template", "deploy/docker/entrypoint.sh",
                 "scripts/start-hidden.ps1", "启动 IvyeaOps.bat", "启动 IvyeaOps (局域网共享).bat"):
        assert "ivyeaops_asgi" in (ROOT / file).read_text(encoding="utf-8-sig")


def test_active_member_registration_not_reactivated_by_cold_import(tmp_path, monkeypatch):
    from app.core import writer
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    member.connect_browser("web:helium10", "fixture", actor="admin", cap=None, on_demand=False, previous="")
    with pytest.raises(RuntimeError, match="授权"):
        writer.check_cold_members(tmp_path)


def test_desktop_only_hashes_once(tmp_path, monkeypatch):
    import bcrypt
    from dotenv import dotenv_values
    from app.core import desktop_bootstrap as bootstrap

    seen = []
    monkeypatch.setattr(bootstrap, "_show", lambda password: seen.append(password) or True)
    config = tmp_path / "server/.env"
    bootstrap.initialize(config)
    password, = seen
    assert password not in config.read_text()
    assert bcrypt.checkpw(password.encode(), dotenv_values(config)["IVYEA_OPS_PASSWORD_HASH"].encode())
    with pytest.raises(FileExistsError):
        bootstrap.initialize(config)
    assert len(seen) == 1


def test_installer_browser_probe_never_creates_business_db(tmp_path):
    import os
    import sys
    import subprocess

    path = tmp_path / "untouched"
    for script in ("install.sh", "install.ps1"):
        assert "from app.core.browser_path import _browser_bin" in (ROOT / "scripts" / script).read_text()
    subprocess.run([sys.executable, "-B", "-c", "from app.core.browser_path import _browser_bin; _browser_bin()"],
                   cwd=ROOT / "server", check=True, env=dict(os.environ, IVYEA_OPS_DATA_DIR=str(path)))
    assert not path.exists()


def test_desktop_does_not_trust_a_foreign_listener_or_forward_bootstrap_env():
    from app.core.secret_env import HARVESTED

    assert {"ADMIN_PASSWORD", "IVYEA_OPS_ADMIN_PASSWORD"} <= set(HARVESTED)
    for file in ("启动 IvyeaOps.bat", "启动 IvyeaOps (局域网共享).bat"):
        script = (ROOT / file).read_text()
        assert "Start-Process 'http" not in script and "Invoke-WebRequest" not in script
    exe = (ROOT / "server/ivyeaops_server.py").read_text()
    assert exe.index("from app.core.config import settings") < exe.index("_create_desktop_shortcut(_desktop_root)")
    assert "with config.bind_socket() as listener" in exe and "if server.started and" in exe


def test_delivery_does_not_clear_download_origin_and_reserves_port_first(tmp_path):
    import os
    import socket
    import subprocess
    import sys

    assert "Unblock-File" not in (ROOT / "scripts/update-exe.ps1").read_text(encoding="utf-8-sig")
    data = tmp_path / "no-import"
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        child = subprocess.run([sys.executable, "-B", "-m", "ivyeaops_asgi", "--host", "127.0.0.1",
                                "--port", str(port), "--no-access-log"], cwd=ROOT / "server", timeout=20,
                               capture_output=True, env=dict(os.environ, IVYEA_OPS_DATA_DIR=str(data)))
        assert child.returncode != 0 and not data.exists()
