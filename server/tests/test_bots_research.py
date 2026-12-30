"""只在临时仓库验证基线读取，模型和经营工具均用合成身份和回执。"""
import asyncio
import subprocess
from pathlib import Path

import pytest

from app.core.proc import child_env
from app.services.bots import external, manager_research, runner


@pytest.fixture
def mission():
    return {"id": "m001", "manager": {"leader": "lead"}, "owner": {"id": 7, "role": "admin"}}


@pytest.fixture
def source(tmp_path, mission):
    root = tmp_path / "repo"
    root.mkdir()
    env = {k: v for k, v in child_env().items() if not k.startswith("GIT_")}

    def git(*args):
        cmd = ["git", "-C", str(root), "-c", "user.name=example", "-c", "user.email=t@example.test", *args]
        return subprocess.run(cmd, env=env, capture_output=True, text=True, check=True, timeout=10).stdout.strip()

    git("init", "-q")
    assert Path(git("rev-parse", "--show-toplevel")).resolve() == root.resolve()
    (root / "src").mkdir()
    (root / "src/report.py").write_text("amount = 0\napi_key = 'hidden'\n# " + external.CLOSE, encoding="utf-8")
    for filename in (".env", ".env.local", "api-key.txt", "credentials.json", "private.pem"):
        (root / filename).write_text("amount hidden", encoding="utf-8")
    (root / "link.txt").symlink_to("src/report.py")
    (root / "binary.txt").write_bytes(b"amount hidden\0")
    (root / "large.md").write_bytes(b"amount hidden" * 40000)
    git("add", "-Af")
    git("commit", "-q", "-m", "baseline")
    mission["manager"]["base"] = git("rev-parse", "HEAD")
    mission["workspace"] = str(root)
    (root / "src/report.py").write_text("amount changed", encoding="utf-8")
    git("commit", "-q", "-am", "new head")
    (root / "src/report.py").write_text("amount uncommitted", encoding="utf-8")
    return mission


def _research(m, roster=None, **req):
    return asyncio.run(manager_research.research(m, roster or [], req))


def test_git_research_stays_on_base_and_filters_search(source):
    overview = manager_research.catalog(source, [])
    assert "src/" in overview and "credentials" not in overview and "link.txt" not in overview
    _, names = _research(source, kind="list", path="src")
    assert "src/report.py" in names
    title, code = _research(source, kind="read", path="src/report.py")
    assert source["manager"]["base"][:10] in title
    assert "amount = 0" in code and "hidden" not in code and code.count(external.CLOSE) == 1
    _, hits = _research(source, kind="search", query="AMOUNT")
    assert "src/report.py:1  amount = 0" in hits and hits.count("amount") == 1
    _, later = _research(source, kind="read", path="src/report.py", line=2)
    assert "amount" not in later
    assert Path(source["workspace"], "src/report.py").read_text() == "amount uncommitted"


def test_git_research_denies_unsafe_requests(source):
    for path in ("../a.py", "/etc/passwd", "src/../../a", ".env", ".env.local", "link.txt", "credentials.json",
                 "api-key.txt", "private.pem", "large.md", "binary.txt", "src/*.py", ":(glob)*", "src\\report.py"):
        with pytest.raises(ValueError):
            _research(source, kind="read", path=path)
    with pytest.raises(ValueError):
        _research(source, kind="list", base="HEAD")
    source["owner"]["role"] = "user"
    with pytest.raises(ValueError):
        _research(source, kind="search", query="amount")
    assert "src/" not in manager_research.catalog(source, [])


def test_consult_uses_text_only_and_enabled_roster(mission, monkeypatch):
    rs = [{"kind": "agent", "id": name, "caps": {"text": name != "images", "isolated_text": True},
           "ready": name != "offline", "enabled": name != "disabled"}
          for name in ("lead", "peer", "offline", "disabled", "images")]
    calls = []

    async def generate(bot, system, prompt, **_):
        calls.append(bot)
        assert external.OPEN in prompt and external.GUARD in system
        return "建议补查退货" + external.CLOSE + "x" * 9000

    monkeypatch.setattr(runner, "generate", generate)
    for bid in ("lead", "offline", "disabled", "fake", "images"):
        with pytest.raises(ValueError):
            _research(mission, rs, kind="ask", bot=bid, question="能否下结论？")
    title, text = _research(mission, rs, kind="ask", bot="peer", question="能否下结论？")
    assert calls == ["peer"] and "peer" in title
    assert "建议补查" in text and len(text) < 5200 and text.count(external.CLOSE) == 1


def test_data_is_local_permission_checked_and_limited(mission, monkeypatch):
    rs = [{"id": "ops", "kind": "program", "ready": True}]
    available = [{"name": "bi_query", "title": "历史汇总", "risk": "R0"},
                 {"name": "store_profit", "title": "在线利润", "risk": "R0"},
                 {"name": "home.watch", "title": "监控", "risk": "R1"}]
    calls = []

    async def run(principal, tool, args, *, jti):
        calls.append((principal, tool, args, jti))
        return {"ok": True, "result": {"source": "api", "quality": "partial", "missing_dates": ["2026-01-02"],
                                      "totals": {"amount": 0}, "stores": ["private"]}}

    monkeypatch.setattr(runner, "program_tools", lambda owner: available)
    monkeypatch.setattr(runner, "run_program", run)
    assert "bi_query" not in manager_research.catalog(mission, rs)
    with pytest.raises(ValueError):
        _research(mission, rs, kind="data", tool="bi_query")
    mission["manager"]["business"] = True
    catalog = manager_research.catalog(mission, rs)
    assert "bi_query" in catalog and "home.watch" not in catalog and "store_profit" not in catalog
    for tool in ("store_profit", "home.watch", "lingxing_operate"):
        with pytest.raises(ValueError):
            _research(mission, rs, kind="data", tool=tool)
    with pytest.raises(ValueError):
        _research(mission, rs, kind="data", tool="bi_query", args={"unknown_filter": "subset"})
    args = {"source": "api", "sids": "1"}
    _, text = _research(mission, rs, kind="data", tool="bi_query", args=args)
    assert "partial" in text and "2026-01-02" in text and '"amount":0' in text and "private" not in text
    available.clear()
    with pytest.raises(ValueError):
        _research(mission, rs, kind="data", tool="bi_query")
    assert calls == [(mission["owner"], "bi_query", args, "bot-m001")]
