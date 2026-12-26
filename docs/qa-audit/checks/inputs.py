"""Exercise missing required inputs and a reviewed set of local empty-store reads."""

from __future__ import annotations
import json
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import subprocess
import hashlib

LISTS = set(
    """ad-audit/list agents/plugins agents/projects agents/projects/archived
agents/settings/notification-preferences agents/user/onboarding-status amazon/audit/list amazon/audit/sources
admin/backups admin/jobs audit auth/admin/permissions-catalog auth/admin/users auth/me bi/status
bots/discussions bots/missions bots/patrol bots/personas/templates bots/roster bots/sources bots/triggers
brain/chat/sessions cockpit/status data-sources/ad-tasks data-sources/operations/profile
data-sources/store-preference data-sources/warehouse deep-analysis/history digital health home/keywords
home/market-watch lingxing/accounts lingxing/audit lingxing/auto/config lingxing/auto/runs lingxing/datasets
lingxing/operate/op-types lingxing/operate/tickets lingxing/optimizer/runs listing/copy-jobs listing/projects
mail/messages mail/stats market/history mcp-admin/tokens notify/budget notify/budget/summary
playbook/history schedules selection/jobs skill-tools/pinned skill-tools/runs skill/trash terminal/live/sessions""".split()
)


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir(exist_ok=True, parents=True)
    assert not sys.flags.optimize and not (out / "inputs.ndjson").exists()
    with tempfile.TemporaryDirectory(prefix="qa-input-") as td:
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
            "QA_TRACE": str(out / "inputs.ndjson"),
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
    password = os.environ["ADMIN_PASSWORD"]
    import dotenv

    dotenv.load_dotenv = lambda *a, **kw: False

    def offline(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen"}:
            raise PermissionError("offline QA")

    sys.addaudithook(offline)
    import trace_qa  # noqa: F401
    from fastapi.testclient import TestClient
    from fastapi.routing import APIRoute
    from app.main import app
    from app.core.config import settings

    assert settings.data_dir == Path.cwd() / "db"
    results = []
    with TestClient(app, headers={"origin": "http://testserver"}, raise_server_exceptions=False) as c:
        assert (
            c.post("/api/auth/login", json={"username": settings.admin_user, "password": password}).json()["role"]
            == "admin"
        )
        node = c.post("/api/desk/nodes", json={"name": "临时桌面"}).json()
        assert node["token"] and node["node"]["online"] is False
        for r in app.routes:
            if not isinstance(r, APIRoute) or not r.path.startswith("/api/"):
                continue
            body = any(f.field_info.is_required() for f in r.dependant.body_params)
            query = any(f.field_info.is_required() for f in r.dependant.query_params)
            for method in sorted(r.methods):
                if not (body or query or method == "GET" and r.path[5:] in LISTS):
                    continue
                if method != "GET" and not body:
                    continue
                name = method + " " + r.path
                uid = "INPUT-" + hashlib.sha256(name.encode()).hexdigest()[:12]
                os.environ["PYTEST_CURRENT_TEST"] = uid + " (call)"
                path = re.sub(r"\{[^}]+\}", "713", r.path)
                headers = {}
                if path.startswith("/api/desk-node/"):
                    deny = c.request(method, path, follow_redirects=False)
                    assert deny.status_code == 401
                    headers["Authorization"] = "Bearer " + node["token"]
                res = c.request(method, path, headers=headers, follow_redirects=False)
                try:
                    payload = res.json()
                except ValueError:
                    payload = None
                code = res.status_code
                if body or query:
                    want = "缺少声明的必填输入，返回 422 和非空字段错误"
                    detail = payload.get("detail") if isinstance(payload, dict) else None
                    ok = (
                        code == 422
                        and isinstance(detail, list)
                        and any(v.get("loc", [None])[0] in ("body", "query") for v in detail)
                    )
                    limited = code in {400, 401, 403, 404, 409, 423, 429, 503}
                else:
                    want = "空白账户读取返回 200，正文可解析为列表或对象"
                    ok = code == 200 and isinstance(payload, (list, dict))
                    limited = code in {400, 403, 404, 409, 423, 429, 503}
                results.append(
                    {
                        "id": uid,
                        "entry": name,
                        "dependency": "隔离 FastAPI / 合成管理员",
                        "expected": want,
                        "status": "PASS" if ok else "BLOCKED" if limited else "FAIL",
                        "actual": str(code) + " " + type(payload).__name__,
                        "evidence": "evidence/inputs.json",
                    }
                )
        assert c.delete("/api/desk/nodes/" + node["node"]["id"]).is_success
        assert (
            c.post("/api/desk-node/hello", json={}, headers={"Authorization": "Bearer " + node["token"]}).status_code
            == 401
        )
    (out / "inputs.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    from collections import Counter

    print(Counter(r["status"] for r in results))
    if not results or any(r["status"] != "PASS" for r in results):
        sys.exit(1)


if __name__ == "__main__":
    if sys.argv[1] == "worker":
        worker(Path(sys.argv[2]))
    else:
        main()
