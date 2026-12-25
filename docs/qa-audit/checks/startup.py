"""A fresh settings migration must be visible in the audit trail."""

from __future__ import annotations
import json
from pathlib import Path
import secrets
import sys
import tempfile
import subprocess


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(exist_ok=True, parents=True)
    assert not sys.flags.optimize and not (out / "startup.json").exists()
    with tempfile.TemporaryDirectory(prefix="qa-init-") as td:
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": td,
            "PYTHONPATH": str(Path("server").resolve(strict=True)),
            "IVYEA_OPS_ROOT": td,
            "IVYEA_OPS_DATA_DIR": td + "/db",
            "IVYEA_HOME": td + "/agent",
            "HERMES_HOME": td + "/hermes",
            "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_AGENT_AUTO_START": "0",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
            "IVYEA_OPS_SECRET": secrets.token_urlsafe(),
            "ADMIN_PASSWORD": secrets.token_urlsafe(),
            "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_OPS_ALLOWED_ORIGINS": "http://testserver",
            "PYTHONUTF8": "1",
            "TMPDIR": td,
        }
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "worker", str(out)],
            cwd=td,
            env=env,
            check=True,
            timeout=400,
        )


def worker(out):
    import dotenv

    dotenv.load_dotenv = lambda *a, **kw: False

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
            raise PermissionError("offline QA")

    sys.addaudithook(offline)
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core import settings_migrate, hub_settings, audit
    from app.core.config import settings

    assert settings.data_dir == Path.cwd() / "db"

    def count(field):
        return sum(
            1 for row in audit.query(module="settings") if row["action"] == "save" and field in row["target"].split(",")
        )

    with TestClient(app):
        flag = settings_migrate.FLAG
        saved = bool(hub_settings.load().get(flag))
        first = count(flag)
        hub_settings.save({"bi_currency": "USD"})
        control = count("bi_currency")
    with TestClient(app):
        second = count(flag)
        control_after = count("bi_currency")
    result = {
        "migration_flag": saved,
        "migration_rows": first,
        "ordinary_rows": control,
        "migration_rows_after_restart": second,
        "ordinary_rows_after_restart": control_after,
    }
    print(result)
    (out / "startup.json").write_text(json.dumps(result, indent=1))
    assert saved and control == control_after == 1, "normal save control"
    assert first == second == 1, "missing audit event during initial settings migration"


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(Path(sys.argv[2]))
    else:
        main()
