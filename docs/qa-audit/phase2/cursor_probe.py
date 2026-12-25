"""Authenticated local ASGI check for SUS-01. Does not assume Cursor is selectable in the UI."""

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

ENDPOINT = "/api/agents/cursor/config"


def worker():
    password = os.environ["ADMIN_PASSWORD"]
    if (Path.cwd() / "db").exists():
        raise ValueError("expected empty store")
    import dotenv

    dotenv.load_dotenv = lambda *a, **kw: False

    def isolate(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
            raise PermissionError("in-process ASGI only")

    sys.addaudithook(isolate)
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.config import settings

    if settings.data_dir != Path.cwd() / "db":
        raise ValueError("expected empty, isolated store")
    with TestClient(app, headers={"origin": "http://testserver"}) as client:
        session = client.post(
            "/api/auth/login", json={"username": settings.admin_user, "password": password}
        )
        if session.json()["role"] != "admin" or client.get("/api/auth/me").json()["role"] != "admin":
            raise ValueError("invalid control session")
        res = client.get(ENDPOINT, follow_redirects=False)
        payload = res.json()
        model = ((payload.get("config") or {}).get("model") or {}).get("modelId")
        print(
            json.dumps(
                {
                    "authenticated": True,
                    "status": res.status_code,
                    "success_and_model": bool(payload.get("success") and model),
                }
            )
        )


def probe(ref):
    sha = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], text=True
    ).strip()
    with tempfile.TemporaryDirectory(prefix="qa-cursor-") as tmp:
        env = {
            "PATH": os.defpath,
            "HOME": tmp,
            "TMPDIR": tmp,
            "PYTHONPATH": tmp + "/server",
            "IVYEA_OPS_ROOT": tmp,
            "IVYEA_OPS_DATA_DIR": tmp + "/db",
            "IVYEA_HOME": tmp + "/agent",
            "HERMES_HOME": tmp + "/hermes",
            "IVYEA_AGENT_URL": "http://127.0.0.1:9",
            "IVYEA_AGENT_AUTO_START": "0",
            "IVYEA_OPS_SKIP_STARTUP_TASKS": "1",
            "IVYEA_OPS_SECRET": secrets.token_urlsafe(),
            "ADMIN_PASSWORD": secrets.token_urlsafe(),
            "IVYEA_OPS_LOG_FILE": "0",
            "IVYEA_OPS_ALLOWED_ORIGINS": "http://testserver",
            "PYTHONUTF8": "1",
        }
        src = subprocess.check_output(["git", "archive", sha, "server/app"])
        subprocess.run(["tar", "-xf", "-"], cwd=tmp, input=src, check=True)
        run = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--worker"],
            cwd=tmp,
            env=env,
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
        return {"commit": sha, "path": ENDPOINT, **json.loads(run.stdout.splitlines()[-1])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--ref", action="append")
    args = parser.parse_args()
    if args.worker:
        worker()
    else:
        rows = [probe(ref) for ref in args.ref or ["HEAD"]]
        print(json.dumps(rows, indent=2))
        sys.exit(int(any(r["status"] != 200 or not r["success_and_model"] for r in rows)))
