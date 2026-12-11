"""2026-12-10：审计「自动」跟随全局智能体（下线 audit_default_runner）+ 审计 / 选品的「数据源」选项。

用户原话：「分析工具里面的 agent 怎么还是显示 IvyeaAgent？没有跟着全局 agent 走啊，而且也没有数据源选项」。
根因是生产配置里有一个界面上从没出现过的 ``audit_default_runner = ivyea-agent``（早年迁移写的），
审计「自动」先认它、不认全局智能体。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Tuple

import pytest

from app.core import hub_settings
from app.services import audit_runner, audit_sources
from app.services.agent_backends import settings as agent_settings
from app.services.agent_backends.protocol import Detection


# ── 审计「自动」跟随全局 ──────────────────────────────────────────────────────

@pytest.fixture()
def settings_file(tmp_path, monkeypatch):
    """配置文件、审计留痕都落在临时目录；环境变量不参与（和 test_settings_migrate 同一套隔离）。"""
    from app.core import secret_env
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    return tmp_path / "hub_settings.json"


def test_legacy_audit_pin_no_longer_overrides_the_global_agent(settings_file):
    """生产的真实状态：全局 = antigravity，老键 audit_default_runner = ivyea-agent → 审计跟全局走。"""
    settings_file.write_text(json.dumps({"global_agent": "antigravity", "audit_default_runner": "ivyea-agent"}),
                             encoding="utf-8")
    assert agent_settings.audit_default() == "antigravity"


def test_untouched_install_still_runs_on_the_bundled_agent(settings_file):
    """没设过全局智能体的老装机：和以前一样是随包那一家（不打断老用户）。"""
    settings_file.write_text(json.dumps({"audit_default_runner": "hermes"}), encoding="utf-8")
    assert agent_settings.audit_default() == agent_settings.DEFAULT_AGENT


def test_retired_key_is_kept_on_disk_but_not_exposed(settings_file):
    """下线的键原样留在文件里（回退旧版本还读得到），但不进界面、不收写入。"""
    settings_file.write_text(json.dumps({"audit_default_runner": "ivyea-agent"}), encoding="utf-8")
    assert "audit_default_runner" in hub_settings.RETIRED
    assert "audit_default_runner" not in hub_settings.visible()
    hub_settings.save({"audit_default_runner": "claude", "global_agent": "claude"})
    on_disk = json.loads(settings_file.read_text(encoding="utf-8"))
    assert on_disk["audit_default_runner"] == "ivyea-agent" and on_disk["global_agent"] == "claude"


def _dets(monkeypatch, ready: Dict[str, bool], default: str):
    dets = {i: Detection(id=i, label=i.title(), installed=True, ready=ok, problem="" if ok else f"{i} 坏了")
            for i, ok in ready.items()}
    monkeypatch.setattr(audit_runner.registry, "ids", lambda: list(dets))
    monkeypatch.setattr(audit_runner.registry, "detect", lambda i, fresh=False: dets[audit_runner.registry.normalize(i)])
    monkeypatch.setattr(audit_runner.registry, "detect_all", lambda fresh=False: list(dets.values()))
    monkeypatch.setattr(audit_runner, "audit_default", lambda: default)
    monkeypatch.setattr(audit_runner.catalog, "label", lambda i: i.title())


def test_auto_label_names_the_global_agent(monkeypatch):
    _dets(monkeypatch, {"ivyea": True, "antigravity": True}, default="antigravity")
    assert audit_runner.status()[0]["label"] == "跟随全局（Antigravity）"


def test_auto_label_says_so_when_the_global_agent_is_down(monkeypatch):
    """全局那家此刻干不了活、换了替补：写明，不让人以为「跟随全局」没生效。"""
    _dets(monkeypatch, {"ivyea": True, "claude": False}, default="claude")
    row = audit_runner.status()[0]
    assert row["label"] == "跟随全局（Claude 不可用，改用 Ivyea）" and row["auto_resolved_to"] == "ivyea-agent"


def test_auto_label_when_nothing_can_run(monkeypatch):
    _dets(monkeypatch, {"ivyea": False}, default="ivyea")
    row = audit_runner.status()[0]
    assert row["label"] == "跟随全局（无可用）" and row["available"] is False and "ivyea 坏了" in row["reason"]


# ── 审计的数据源 ─────────────────────────────────────────────────────────────

class _Src:
    def __init__(self, sid: str, label: str, ok: bool, why: str = "") -> None:
        self.id, self.label, self._ok, self._why = sid, label, ok, why

    def ready(self) -> Tuple[bool, str]:
        return self._ok, self._why


class _Boom(_Src):
    def ready(self) -> Tuple[bool, str]:
        raise RuntimeError("读配置炸了")


@pytest.fixture()
def fake_sources(monkeypatch):
    reg: Dict[str, Any] = {
        "sorftime": _Src("sorftime", "Sorftime", True),
        "helium10": _Src("helium10", "Helium 10", False, "到「系统配置 → 数据源」添加 Helium 10"),
    }
    monkeypatch.setattr(audit_sources, "_registry", lambda: reg)
    return reg


def test_audit_source_options_list_every_source(fake_sources):
    rows = audit_sources.options()
    assert rows[0] == {"id": "", "label": "全部已接的", "ready": True, "note": ""}
    assert [r["id"] for r in rows[1:]] == ["sorftime", "helium10"]
    h10 = rows[2]
    assert h10["ready"] is False and "添加 Helium 10" in h10["note"]


def test_audit_source_options_survive_a_broken_source(fake_sources):
    fake_sources["boom"] = _Boom("boom", "坏的", True)
    row = audit_sources.options()[-1]
    assert row["id"] == "boom" and row["ready"] is False and row["note"]


def test_audit_source_clean(fake_sources):
    assert audit_sources.clean("") == "" and audit_sources.clean(None) == ""
    assert audit_sources.clean(" Sorftime ") == "sorftime"
    with pytest.raises(ValueError, match="Helium 10 现在用不了"):
        audit_sources.clean("helium10")
    with pytest.raises(ValueError, match="不认识的数据源"):
        audit_sources.clean("nope")


def test_audit_source_brief_is_agent_neutral(fake_sources):
    assert audit_sources.brief("") == ""
    text = audit_sources.brief("sorftime")
    assert "「Sorftime」" in text and "来自哪个数据源" in text
    for vendor_tool in ("ivyea_datasource_call", "mcp__", "product_detail"):
        assert vendor_tool not in text


@pytest.mark.asyncio
async def test_start_job_records_the_source_and_puts_it_in_the_prompt(tmp_path, monkeypatch, fake_sources):
    import asyncio

    from app.services import asin_audit
    from app.services.agent_backends.protocol import TaskResult

    monkeypatch.setattr(asin_audit, "AUDIT_ROOT", tmp_path)
    monkeypatch.setattr(audit_runner, "resolve", lambda pref: (audit_runner.Resolved("fake", "假智能体", "fake"), ""))
    seen: Dict[str, Any] = {}

    class Fake:
        async def run_task(self, req):
            seen["prompt"] = req.prompt
            return TaskResult(text='# 报告\n```json\n{"asin": "B0TEST1234"}\n```')

    monkeypatch.setattr(audit_runner.registry, "get", lambda _id: Fake())
    job = await asin_audit.start_job("B0TEST1234", "US", "full", runner_pref="auto", source="sorftime")
    for _ in range(50):
        if job.status in ("done", "failed"):
            break
        await asyncio.sleep(0.02)
    assert job.status == "done", job.error
    meta = json.loads((tmp_path / job.job_id / "meta.json").read_text(encoding="utf-8"))
    assert meta["source"] == "sorftime"
    assert "这次指定用「Sorftime」取证" in seen["prompt"]

    with pytest.raises(ValueError, match="Helium 10"):
        await asin_audit.start_job("B0TEST1234", "US", "full", runner_pref="auto", source="helium10")


# ── 选品的数据源 ─────────────────────────────────────────────────────────────

def test_selection_source_options_grey_out_sources_that_cannot_run_the_sop(monkeypatch):
    """有选品适配器的家照实判配好没有；没有适配器的也列出来、灰掉、写明为什么（不让人以为没这个选项）。"""
    from app.services.insight import keyword_sources
    from app.services.selection import source_choice, sources

    monkeypatch.setattr(keyword_sources, "SOURCES", {
        "sorftime": _Src("sorftime", "Sorftime", True),
        "helium10": _Src("helium10", "Helium 10", True),
        "acme": _Src("acme", "Acme", True),            # 关键词源有、选品适配器没有
    })
    monkeypatch.setattr(sources, "configured", lambda s: s in ("sorftime", "helium10"))
    rows = {r["id"]: r for r in source_choice.options()}
    assert rows["sorftime"]["ready"] is True and rows["helium10"]["ready"] is True
    assert rows["acme"]["ready"] is False and "Acme 的选品适配还没做" in rows["acme"]["note"]

    assert source_choice.pick("") == "sorftime" and source_choice.pick(None) == "sorftime"
    assert source_choice.pick("helium10") == "helium10"
    with pytest.raises(ValueError, match="选品适配还没做"):
        source_choice.pick("acme")
    with pytest.raises(ValueError, match="不认识"):
        source_choice.pick("nope")


def test_selection_registry_has_an_adapter_for_every_registered_source():
    """注册表里每一家都要真有适配器：configured / cost_rules / 会话类，会话类有 SOP 用到的方法。"""
    from app.services.selection import sources

    needed = {"discover": ("discover", "top_node_id"), "resolve_asin": ("resolve_asin", "candidate_for"),
              "market": ("market",), "competitors": ("competitors",), "keywords": ("keyword", "category_keywords"),
              "voc": ("voc",), "sourcing": ("sourcing",), "patents": ("patents",)}
    for sid, spec in sources.REGISTRY.items():
        mod = sources._module(sid)
        assert callable(mod.configured) and set(mod.cost_rules()) >= {"base", "voc_each", "patents", "discover_page"}
        cls = getattr(mod, spec.session_class)
        for name in ("session", "spent", "credit_left", "market", "competitors", "keyword", "category_keywords"):
            assert hasattr(cls, name), (sid, name)
        for cap in spec.capabilities:
            for name in needed[cap]:
                assert hasattr(cls, name), (sid, cap, name)


def test_selection_estimate_only_counts_what_the_source_can_do():
    from app.services.selection import sources

    profile = {"voc_top": 8, "patents": True}
    assert sources.estimate_cost(profile, "sorftime") == 23 + 8 + 60
    xy = sources.cost_rules("xiyou")
    assert sources.estimate_cost(profile, "xiyou") == xy["base"]          # 西柚没有买家声音 / 专利，不算进去
    h10 = sources.cost_rules("helium10")
    assert sources.estimate_cost(profile, "helium10") == h10["base"] + 8 * h10["voc_each"]


def test_selection_pick_without_any_source_explains_the_fix(monkeypatch):
    from app.services.selection import source_choice, sources

    monkeypatch.setattr(sources, "configured", lambda s: False)
    with pytest.raises(ValueError, match="Helium 10 / 西柚"):
        source_choice.pick("")
