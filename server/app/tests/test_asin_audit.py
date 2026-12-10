"""Basic tests for ASIN audit routes.

These don't actually spawn claude — they mock start_job to verify the
routing, validation, and download plumbing.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Redirect audit root to a tmp dir so tests don't pollute real data.
    monkeypatch.setenv("IVYEA_OPS_DEV_MODE", "1")
    monkeypatch.setenv("IVYEA_OPS_AUTH_DISABLED", "1")
    # Import lazily so env vars take effect.
    from app.main import app
    from app.services import asin_audit

    asin_audit.AUDIT_ROOT = tmp_path / "audits"
    asin_audit.AUDIT_ROOT.mkdir(parents=True, exist_ok=True)
    with TestClient(app) as c:
        yield c


def test_split_report_and_json_extracts_tail_block():
    from app.services.asin_audit import _split_report_and_json

    raw = (
        "# Report\n\nbody text\n\n"
        "```json\n"
        '{"overview":{"asin":"B01"},"scorecard":[]}\n'
        "```\n"
    )
    md, data = _split_report_and_json(raw)
    assert "```json" not in md
    assert data is not None
    assert data["overview"]["asin"] == "B01"


def test_split_report_and_json_repairs_quotes_and_keeps_text_after_the_block():
    """2026-12-03 广告审计实跑：JSON 里一句「增长点就在"厚"这个属性上」让结构化结果整块丢掉
    （xlsx / HTML / 交付物都下不了）；块后面「需要你拍板的点」也被切掉了。"""
    from app.services.asin_audit import _split_report_and_json

    raw = (
        "# Report\n\nbody text\n\n"
        "```json\n"
        '{"findings": [{"reasoning": "增长点就在"厚"这个属性上"}],}\n'
        "```\n\n"
        "## 需要你拍板的点\n1. 要不要放开精准否定\n"
    )
    md, data = _split_report_and_json(raw)
    assert data == {"findings": [{"reasoning": '增长点就在"厚"这个属性上'}]}
    assert "```json" not in md and "body text" in md and "需要你拍板的点" in md


def test_split_report_and_json_missing_returns_raw():
    from app.services.asin_audit import _split_report_and_json

    raw = "# Report\n\njust markdown no json\n"
    md, data = _split_report_and_json(raw)
    assert md == raw
    assert data is None


def test_list_jobs_returns_empty(tmp_path, monkeypatch):
    from app.services import asin_audit

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path / "empty")
    (tmp_path / "empty").mkdir()
    assert asin_audit.list_jobs() == []


def test_list_jobs_reads_meta(tmp_path, monkeypatch):
    from app.services import asin_audit

    root = tmp_path / "r"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)
    jd = root / "abc123"
    jd.mkdir()
    (jd / "meta.json").write_text(
        json.dumps(
            {
                "job_id": "abc123",
                "asin": "B01",
                "marketplace": "US",
                "mode": "full",
                "status": "done",
                "created_at": "2026-05-12T10:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    rows = asin_audit.list_jobs()
    assert len(rows) == 1
    assert rows[0]["job_id"] == "abc123"
    assert rows[0]["status"] == "done"


def test_download_path_md_and_json(tmp_path, monkeypatch):
    from app.services import asin_audit

    root = tmp_path / "r2"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)
    jd = root / "xyz"
    jd.mkdir()
    (jd / "report.md").write_text("# md", encoding="utf-8")
    (jd / "report.json").write_text("{}", encoding="utf-8")

    assert asin_audit.download_path("xyz", "md") == jd / "report.md"
    assert asin_audit.download_path("xyz", "json") == jd / "report.json"
    assert asin_audit.download_path("xyz", "csv") is None
    assert asin_audit.download_path("missing", "md") is None


def test_download_xlsx_builds_from_structured_json(tmp_path, monkeypatch):
    """xlsx should be generated on-demand from report.json with all sheets."""
    from openpyxl import load_workbook

    from app.services import asin_audit

    root = tmp_path / "r3"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)
    jd = root / "xlsxjob"
    jd.mkdir()
    structured = {
        "overview": {
            "asin": "B0TEST1234",
            "marketplace": "US",
            "category": "Trail Cameras",
            "title_summary": "Solar 4G cellular cam",
            "key_specs": "4G, Solar, IP66",
            "top_risk": "主图合规风险",
        },
        "scorecard": [
            {"dimension": "语义检索匹配度", "score": 6, "note": "缺少核心关键词"},
            {"dimension": "COSMO 知识图谱对齐度", "score": 5, "note": "未建立同义簇"},
        ],
        "priorities": [
            {"level": "P0", "issue": "主图含文字", "evidence": "违反主图规则", "action": "重拍主图"},
        ],
        "ad_plan": {
            "campaigns": [
                {"name": "SP-Exact-核心", "type": "SP", "targeting": "Exact",
                 "bid_range": "$0.8-1.2", "budget": "$20/d", "strategy": "守位"},
            ],
            "keywords_exact": [
                {"keyword": "cellular trail camera", "bid": "$1.10", "reason": "核心词"},
            ],
            "keywords_phrase_broad": [],
            "negatives_immediate": [{"term": "battery", "reason": "低转化"}],
            "negatives_watch": ["wifi camera"],
        },
        "rewrites": {
            "title": "Solar Cellular Trail Camera 4G LTE 24MP",
            "bullets": ["要点1", "要点2", "要点3", "要点4", "要点5"],
            "qa": [{"q": "支不支持太阳能？", "a": "内置太阳能板"}],
            "backend_terms": "trail cam solar 4g",
            "image_plan": {"main_image": ["透明底展示"]},
            "aplus_plan": ["场景对比模块"],
            "compliance_reminders": ["不做医疗宣称"],
        },
    }
    (jd / "report.json").write_text(
        json.dumps(structured, ensure_ascii=False), encoding="utf-8"
    )
    (jd / "meta.json").write_text(
        json.dumps({
            "job_id": "xlsxjob", "asin": "B0TEST1234", "marketplace": "US",
            "mode": "full", "status": "done",
            "created_at": "2026-05-12T10:00:00+00:00",
            "finished_at": "2026-05-12T10:05:00+00:00",
            "runner_used": "hermes",
        }),
        encoding="utf-8",
    )

    xp = asin_audit.download_path("xlsxjob", "xlsx")
    assert xp is not None and xp.is_file()
    assert xp.name == "report.xlsx"

    wb = load_workbook(xp)
    expected = ["概览", "七维评分", "语义盲区", "COSMO节点", "Rufus问答",
                "用户行为信号", "竞品差异化", "优先级改进", "广告活动",
                "关键词-Exact", "关键词-Phrase", "否定词", "改写稿"]
    assert wb.sheetnames == expected
    # Spot-check content plumbed through correctly.
    assert wb["概览"]["B2"].value == "B0TEST1234"
    assert wb["七维评分"]["A2"].value == "语义检索匹配度"
    assert wb["广告活动"]["A2"].value == "SP-Exact-核心"
    # keywords_phrase_broad was empty → placeholder row.
    assert wb["关键词-Phrase"]["A2"].value == "（本次报告未提供）"


def test_download_html_renders_self_contained(tmp_path, monkeypatch):
    """ASIN audit HTML export should be standalone, include md body + palette."""
    from app.services import asin_audit

    root = tmp_path / "r_html"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)
    jd = root / "htmlasin"
    jd.mkdir()
    raw_md = (
        "# ASIN B0TEST1234 审计\n\n"
        "## 概览\n\n产品是 solar cellular trail camera。\n\n"
        "## 亮点\n\n- 4G 全网通\n- IP66 防护\n- 太阳能板\n\n"
        "| 维度 | 分数 |\n| --- | --- |\n| 关键词匹配 | 6 |\n| 图片合规 | 3 |\n"
    )
    structured = {
        "asin": "B0TEST1234",
        "marketplace": "US",
        "category": "Trail Cameras",
        "verdict": "中等健康度，主图合规需优先处理",
        "strengths": ["4G 全网通", "IP66 防护"],
        "recommendations": [
            {"level": "P0", "issue": "主图含文字", "action": "重拍主图"},
        ],
    }
    (jd / "report.md").write_text(raw_md, encoding="utf-8")
    (jd / "report.json").write_text(
        json.dumps(structured, ensure_ascii=False), encoding="utf-8",
    )
    (jd / "meta.json").write_text(
        json.dumps({
            "job_id": "htmlasin", "asin": "B0TEST1234", "marketplace": "US",
            "mode": "full", "status": "done", "runner_used": "hermes",
            "created_at": "2026-05-12T10:00:00+00:00",
            "finished_at": "2026-05-12T10:05:00+00:00",
        }),
        encoding="utf-8",
    )

    hp = asin_audit.download_path("htmlasin", "html")
    assert hp is not None and hp.is_file() and hp.name == "report.html"
    text = hp.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert "<style>" in text
    # Self-contained: CSS is inlined (look for a known selector)
    assert ".ov-grid" in text and ".md" in text
    # Markdown body rendered to HTML (tables + lists)
    assert "<h1" in text or "<h2" in text
    assert "solar cellular trail camera" in text
    assert "4G 全网通" in text
    # Structured overview tiles + verdict
    assert "B0TEST1234" in text
    assert "主图合规" in text or "主图含文字" in text
    # No fmt=html falls through when neither md nor json exists.
    empty_jd = root / "emptyjob"
    empty_jd.mkdir()
    assert asin_audit.download_path("emptyjob", "html") is None


def test_runner_status_comes_from_the_agent_registry(monkeypatch):
    """执行器选择器：一行「自动」+ 五家各一行，名字用老执行器名（前端和老任务认它）。"""
    from app.services import asin_audit, audit_runner
    from app.services.agent_backends.protocol import Detection

    dets = [Detection(id=i, label=i.title(), installed=True, ready=(i != "hermes"),
                      problem="" if i != "hermes" else "没登录")
            for i in ("ivyea", "claude", "codex", "antigravity", "hermes")]
    monkeypatch.setattr(audit_runner.registry, "detect_all", lambda fresh=False: dets)
    monkeypatch.setattr(audit_runner.registry, "detect", lambda i, fresh=False: next(d for d in dets if d.id == i))
    monkeypatch.setattr(audit_runner, "audit_default", lambda: "ivyea")
    rows = asin_audit.runner_status()
    names = [r["name"] for r in rows]
    assert names[0] == "auto" and rows[0]["auto_resolved_to"] == "ivyea-agent"
    assert set(names[1:]) == {"ivyea-agent", "claude", "codex", "antigravity", "hermes"}
    hermes = next(r for r in rows if r["name"] == "hermes")
    assert hermes["available"] is False and hermes["reason"] == "没登录"


@pytest.mark.asyncio
async def test_start_job_accepts_every_registered_runner_name(tmp_path, monkeypatch):
    from app.services import asin_audit, audit_runner

    root = tmp_path / "audits"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)
    monkeypatch.setattr(audit_runner, "resolve",
                        lambda pref: (audit_runner.Resolved("ivyea", "IvyeaAgent", "ivyea-agent"), ""))

    async def fake_run(job):
        job.status = "done"
        asin_audit._write_meta(job)

    monkeypatch.setattr(asin_audit, "_run_job", fake_run)

    job = await asin_audit.start_job(
        asin="B0TEST1234",
        marketplace="US",
        mode="full",
        runner_pref="ivyea-agent",
    )
    await asyncio.sleep(0)

    assert job.runner_pref == "ivyea-agent"
    assert (root / job.job_id / "meta.json").is_file()
    with pytest.raises(ValueError):
        await asin_audit.start_job(asin="B0TEST1234", marketplace="US", mode="full", runner_pref="nope")


@pytest.mark.asyncio
async def test_run_job_saves_report_json_and_steps(tmp_path, monkeypatch):
    """跑完：stdout.log = 完整正文，report.md / report.json 拆开，过程事件存 steps.json；
    交给智能体的是「只读 + 技能 + 知识检索」，不点任何一家的名字。"""
    from app.services import asin_audit, audit_runner
    from app.services.agent_backends.protocol import TaskResult

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path)
    seen = {}

    class Fake:
        label = "假智能体"

        async def run_task(self, req):
            seen["req"] = req
            req.on_progress("text", "# 报告\n")
            req.on_progress("step", "正在调用 product_detail…")
            return TaskResult(text='# 报告\n正文\n```json\n{"asin": "B0TEST1234"}\n```',
                              events=[{"type": "tool_use", "name": "product_detail"}])

    monkeypatch.setattr(audit_runner, "resolve", lambda pref: (audit_runner.Resolved("fake", "假智能体", "fake"), ""))
    monkeypatch.setattr(audit_runner.registry, "get", lambda _id: Fake())
    job = asin_audit.Job(job_id="runjob0001", asin="B0TEST1234", marketplace="US", mode="full")
    await asin_audit._run_job(job)

    assert job.status == "done", job.error
    jd = tmp_path / job.job_id
    assert (jd / "report.md").read_text(encoding="utf-8").startswith("# 报告")
    assert json.loads((jd / "report.json").read_text(encoding="utf-8")) == {"asin": "B0TEST1234"}
    assert json.loads((jd / "steps.json").read_text(encoding="utf-8"))[0]["name"] == "product_detail"
    req = seen["req"]
    assert req.write is False and req.retrieval is True
    assert req.skill == asin_audit.AUDIT_SKILL and req.builtin_skill == asin_audit.AUDIT_BUILTIN_SKILL
    assert "B0TEST1234" in req.prompt


def test_sweep_stale_running_rewrites_ghost_jobs(tmp_path, monkeypatch):
    """A crash/restart leaves status=running on disk with no live subprocess;
    sweep_stale_running must flip them to failed so the UI stops spinning."""
    from app.services import asin_audit

    root = tmp_path / "stale"
    root.mkdir()
    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", root)

    # Ghost running job.
    ghost = root / "ghostjob"
    ghost.mkdir()
    (ghost / "meta.json").write_text(
        json.dumps({
            "job_id": "ghostjob", "asin": "B0GHOSTXXX", "marketplace": "US",
            "mode": "full", "status": "running",
            "created_at": "2026-05-12T10:00:00+00:00",
            "started_at": "2026-05-12T10:00:05+00:00",
        }),
        encoding="utf-8",
    )

    # Ghost queued job (also stale — was never picked up).
    queued = root / "queuedjob"
    queued.mkdir()
    (queued / "meta.json").write_text(
        json.dumps({
            "job_id": "queuedjob", "asin": "B0QUEUEXXX", "marketplace": "US",
            "mode": "full", "status": "queued",
            "created_at": "2026-05-12T10:01:00+00:00",
        }),
        encoding="utf-8",
    )

    # Already-done job must be left alone.
    done = root / "donejob"
    done.mkdir()
    (done / "meta.json").write_text(
        json.dumps({
            "job_id": "donejob", "asin": "B0DONEXXXX", "marketplace": "US",
            "mode": "full", "status": "done",
            "created_at": "2026-05-12T09:00:00+00:00",
            "finished_at": "2026-05-12T09:10:00+00:00",
        }),
        encoding="utf-8",
    )

    assert asin_audit.sweep_stale_running() == 2

    g = json.loads((ghost / "meta.json").read_text(encoding="utf-8"))
    assert g["status"] == "failed"
    assert "重启" in (g.get("error") or "")
    assert g.get("finished_at")  # was filled in

    q = json.loads((queued / "meta.json").read_text(encoding="utf-8"))
    assert q["status"] == "failed"

    # untouched.
    d = json.loads((done / "meta.json").read_text(encoding="utf-8"))
    assert d["status"] == "done"

    # idempotent: second sweep has nothing to do.
    assert asin_audit.sweep_stale_running() == 0
