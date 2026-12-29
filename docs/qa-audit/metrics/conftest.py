"""单进程独立运行。本目录的用例不依赖 CI 密钥，也不向外建立连接。"""

import json
import os
from pathlib import Path
import runpy
import socket
import tempfile

import pytest

if not Path("app/services/bi/query.py").is_file():
    raise RuntimeError("请在 server/ 下单独运行 python -m pytest ../docs/qa-audit/metrics")

# 在任何 app 导入之前隔离。重用后端禁止读取 .env、控制真实 Agent 等措施。
_sandbox = tempfile.TemporaryDirectory(prefix="ivyea-qa-metrics-")
for key in list(os.environ):
    if key.startswith(("IVYEA_", "HERMES_", "SORFTIME_", "OPENAI_", "ANTHROPIC_")):
        del os.environ[key]
os.environ.update(HOME=_sandbox.name, USERPROFILE=_sandbox.name, TMPDIR=_sandbox.name)
tempfile.tempdir = _sandbox.name
_isolate_data_dir = runpy.run_path("conftest.py")["_isolate_data_dir"]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services import warehouse
    from app.services.bi import sync

    def deny(*args, **kwargs):
        raise RuntimeError("指标审计不允许外部连接")

    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket.socket, "connect_ex", deny)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    monkeypatch.setattr(sync, "currency", lambda: "USD")
    assert settings.data_dir.resolve() == tmp_path.resolve()


@pytest.fixture
def http():
    from fastapi.testclient import TestClient

    from app.core.security import ADMIN_ID, require_user, require_admin, require_user_info
    from app.main import app

    old = app.dependency_overrides.copy()
    app.dependency_overrides.update(
        {
            require_admin: lambda: ADMIN_ID,
            require_user: lambda: ADMIN_ID,
            require_user_info: lambda: {"role": "admin", "id": ADMIN_ID},
        }
    )
    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old)


@pytest.fixture
def rev():
    from app.services.data_gateway import member, routing

    return member.connect_browser(routing.LX, "test-fixture", actor="qa", cap=None, on_demand=False, previous="")


_rows = {}


@pytest.fixture
def observe(request):
    return lambda data: setattr(request.node, "actual", json.dumps(data, ensure_ascii=False))


def pytest_collection_finish(session):
    for item in session.items:
        number, expected = item.obj.__doc__.strip().split(" ", 1)
        ident = "DATA-" + number
        if hasattr(item, "callspec"):
            ident += "-" + item.callspec.id
        assert ident not in {r["id"] for r in _rows.values()}
        _rows[item.nodeid] = {
            "id": ident,
            "entry": item.name,
            "dependency": "后端业务代码及临时 SQLite，第三方输入为虚构夹具",
            "expected": expected,
            "status": "NOT TESTED",
            "actual": "尚未运行",
            "evidence": "metrics/run.txt#" + item.name,
        }


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    row = _rows[item.nodeid]
    if report.failed or report.skipped or report.when == "call":
        row["status"] = "FAIL" if report.failed else "BLOCKED" if report.skipped else "PASS"
        row["actual"] = getattr(item, "actual", "断言已满足" if report.passed else "参见运行日志")


def pytest_sessionfinish(session, exitstatus):
    if dest := os.getenv("QA_METRICS_JSON"):
        Path(dest).write_text(json.dumps(list(_rows.values()), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
