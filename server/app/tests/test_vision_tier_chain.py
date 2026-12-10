"""视觉三档降级链在 IvyeaOps 侧的判定与排序。

盯住的故障：只看主脑 caps.vision → 主脑是纯文本模型时整条视觉链被判死，Listing 静默空转。
老的「OpenAI 视觉 key / 全局兜底槽」已搬进独立的看图槽（见 tests/test_settings_migrate.py）。
"""
from __future__ import annotations

import pytest


@pytest.fixture
def ai(monkeypatch):
    """全局智能体 = IvyeaAgent、没配看图模型、agent 不在线；每个用例自己声明 agent 的 /health。"""
    from app.services import ai_synthesis_service as mod
    from app.services import ivyea_agent_service
    from app.services.agent_backends import registry, vision_slot
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    monkeypatch.setattr(vision_slot, "config", lambda: None)
    monkeypatch.setattr(ivyea_agent_service, "availability", lambda: {"available": False})
    monkeypatch.setattr(registry.get("ivyea"), "_vision_cache", (0.0, {}))
    return mod


def _serve_at(monkeypatch, tier: int, *, chain: bool = True, main_vision: bool = False) -> None:
    from app.services import ivyea_agent_service
    from app.services.agent_backends import registry
    health = {"model": {"capabilities": {"vision": main_vision}}}
    if chain:
        health["vision_chain"] = {
            "tier": tier, "effective": tier > 0,
            "main": {"vision": tier == 1}, "sidecar": {"model": "qwen2.5-vl-72b" if tier == 2 else ""},
            "local_cv": {"ocr_engine": "RapidOCR (ONNX) 1.4.4" if tier == 3 else ""}}
    monkeypatch.setattr(ivyea_agent_service, "availability", lambda: {"available": True, "health": health})
    monkeypatch.setattr(registry.get("ivyea"), "_vision_cache", (0.0, {}))


def test_text_only_main_brain_no_longer_kills_the_chain(ai, monkeypatch):
    """主脑没视觉 ≠ 这条链没视觉。T3 也必须算"能接带图任务"。"""
    from app.services.agent_backends import vision_router
    _serve_at(monkeypatch, 3)
    assert ai.has_vision_capability() is True
    r = vision_router.route()
    assert (r.kind, r.agent) == ("chain", "ivyea")     # 种类按能力（降级链），是谁另放在 agent 字段
    assert ai.vision_tier() == 3
    assert "本地 CV" in ai.vision_tier_label()
    assert "RapidOCR" in ai.vision_tier_label()


@pytest.mark.parametrize("tier", [1, 2])
def test_agent_keeps_pole_position_when_it_really_sees(ai, monkeypatch, tier):
    """T1/T2 是真的看得见画面。"""
    _serve_at(monkeypatch, tier)
    assert ai.vision_tier() == tier


def test_no_provider_at_all_is_tier_zero(ai):
    assert ai.has_vision_capability() is False
    assert ai.vision_tier() == 0
    assert ai.vision_tier_label() == "无视觉能力"


def test_old_serve_without_vision_chain_keeps_old_behaviour(ai, monkeypatch):
    """老版本 agent 不回 vision_chain → 退回旧判据，绝不因为字段缺失就判它更强。"""
    from app.services.agent_backends import registry
    _serve_at(monkeypatch, 0, chain=False, main_vision=False)
    assert registry.get("ivyea").can_see() is False
    _serve_at(monkeypatch, 0, chain=False, main_vision=True)
    assert registry.get("ivyea").can_see() is True
    assert ai.vision_tier() == 1


# ── 全局智能体换成别家（2026-12-09）──────────────────────────────────────

def test_global_agent_that_sees_reads_images_itself(ai, monkeypatch):
    """全局智能体能看图（Claude）→ 直接它看，不用另配看图接口。"""
    from app.services.agent_backends import registry, vision_router
    monkeypatch.setattr(registry, "current_id", lambda: "claude")
    r = vision_router.route()
    assert (r.kind, r.tier) == ("agent", 1)
    assert "Claude" in ai.vision_tier_label()


def test_blind_global_agent_uses_the_vision_slot(ai, monkeypatch):
    """全局智能体看不了图（Hermes）→ 配了看图模型就用它。"""
    from app.services.agent_backends import registry, vision_router, vision_slot
    monkeypatch.setattr(registry, "current_id", lambda: "hermes")
    monkeypatch.setattr(vision_slot, "config", lambda: {"model": "Qwen/Qwen3-VL", "api_key": "k", "base_url": "u"})
    r = vision_router.route()
    assert (r.kind, r.tier) == ("slot", 2)
    assert "Qwen/Qwen3-VL" in r.label


def test_blind_global_agent_without_slot_borrows_ivyea(ai, monkeypatch):
    """没配看图模型 → 装着 IvyeaAgent 就让它代看，标签写清楚是代看。"""
    from app.services.agent_backends import registry, vision_router
    monkeypatch.setattr(registry, "current_id", lambda: "hermes")
    _serve_at(monkeypatch, 3)
    r = vision_router.route()
    assert (r.kind, r.tier, r.agent) == ("chain", 3, "ivyea")
    assert "代看" in r.label


def test_blind_and_nothing_configured_says_where_to_go(ai, monkeypatch):
    import asyncio

    from app.services.agent_backends import registry, vision_router
    monkeypatch.setattr(registry, "current_id", lambda: "hermes")

    async def run():
        return [x async for x in vision_router.see("看看", ["data:image/png;base64,AA=="])]
    out = asyncio.run(run())
    assert out[0][0] == "error" and "看图" in out[0][1] and "系统配置" in out[0][1]


# ── 视觉槽下推 ────────────────────────────────────────────────────────────

def test_vision_slot_push_prefers_the_dedicated_slot():
    from app.services.ivyea_agent_service import _agent_vision_payload

    got = _agent_vision_payload({
        "vision_provider": "siliconflow", "vision_api_key": "sk-v",
        "vision_base_url": "https://api.siliconflow.cn/v1", "vision_model": "Qwen/Qwen2.5-VL-72B",
        "assistant_provider": "openai", "assistant_api_key": "sk-a", "assistant_model": "gpt-4o",
    })
    assert got["model"] == "Qwen/Qwen2.5-VL-72B"
    assert got["provider"] == "siliconflow"


def test_empty_slot_resolves_to_a_clear_payload():
    from app.services.ivyea_agent_service import _agent_vision_payload

    assert _agent_vision_payload({}) == {"model": ""}
    # 有 key 没 model 也算没配
    assert _agent_vision_payload({"vision_api_key": "sk-v"}) == {"model": ""}


def test_sync_never_pushes_an_unsolicited_clear(monkeypatch):
    """ops 没配视觉槽 ≠ agent 那边也该没有。

    CLI 用户完全可能自己 `ivyea config set vision_slot`。每次同步都无脑推一条
    空 model 会把它悄悄清掉，用户只会看到"某天起视觉突然降级了"且毫无线索。
    只有本进程确实推过非空槽位、之后又被清空（= 用户在界面上删了它）才推清除。
    """
    from app.services import ivyea_agent_service as svc

    calls: list = []
    monkeypatch.setattr(svc, "request_json",
                        lambda method, path, payload=None, **k: calls.append((path, payload)) or {"ok": True})
    monkeypatch.setattr(svc, "_VISION_SLOT_PUSHED", False)
    monkeypatch.setattr(svc, "_LAST_MODEL_SYNC_SIGNATURE", "")

    base = {"ivyea_agent_provider": "deepseek", "ivyea_agent_model": "deepseek-chat",
            "ivyea_agent_api_key": "sk-a"}

    # 1) ops 没配视觉槽 → 完全不碰 agent 的视觉配置
    svc.sync_model_settings(dict(base), force=True)
    assert [p for p, _ in calls] == ["/v1/model/configure"]

    # 2) 用户在界面配上了 → 推下去
    calls.clear()
    svc.sync_model_settings({**base, "vision_provider": "openai",
                             "vision_api_key": "sk-v", "vision_model": "gpt-4o"}, force=True)
    assert ("/v1/config/vision", {"provider": "openai", "model": "gpt-4o",
                                  "base_url": "", "api_key": "sk-v"}) in calls

    # 3) 用户又把它删了 → 这次要推清除
    calls.clear()
    svc.sync_model_settings(dict(base), force=True)
    assert ("/v1/config/vision", {"model": ""}) in calls

    # 4) 已经清过了，再同步就不该反复推
    calls.clear()
    svc.sync_model_settings(dict(base), force=True)
    assert [p for p, _ in calls] == ["/v1/model/configure"]


# ── Listing 按档位分流 ────────────────────────────────────────────────────

def _run(coro):
    import asyncio
    return asyncio.run(coro)


def test_reference_templates_skipped_loudly_without_semantic_vision(monkeypatch):
    """T3 下版式逆向必须**留下跳过原因**，而不是静默返回空。

    旧行为 `if not has_vision(): return []` —— 用户拿到一份莫名其妙少了参考版式的
    方案，没有任何解释，也不知道配个视觉模型就能解锁。
    """
    from app.services.listing import visual_profile as VP

    monkeypatch.setattr(VP, "has_semantic_vision", lambda: False)
    monkeypatch.setattr(VP, "vision_tier_label", lambda: "本地 CV 度量（OCR：RapidOCR）")
    monkeypatch.setattr(VP, "_reference_images", lambda d: [f"http://x/{i}.jpg" for i in range(6)])

    scrape: dict = {}
    assert _run(VP._analyze_reference_templates(scrape)) == []

    notes = VP._analysis_notes(scrape)
    assert len(notes) == 1
    assert notes[0]["code"] == "no_semantic_vision"
    assert "本地 CV 度量" in notes[0]["message"]
    assert "已跳过" in notes[0]["message"]


def test_skip_notes_reach_the_plan_quality(monkeypatch):
    """跳过说明要走前端已有的 issues 通道，且 severity=info 不参与扣分——
    降级不是方案缺陷，标成 warning/error 会误导用户去改一个没问题的方案。"""
    from app.services.listing import shot_plan as SP
    from app.services.listing import visual_profile as VP

    monkeypatch.setattr(SP, "_cached_white_product_source", lambda d: "")
    monkeypatch.setattr(SP, "_creative_plan_quality", lambda *a: {"score": 90, "ready": True, "issues": []})
    monkeypatch.setattr(SP, "vision_tier", lambda: 3)
    monkeypatch.setattr(SP, "vision_tier_label", lambda: "本地 CV 度量")

    scrape: dict = {}
    VP._note_skipped_analysis(scrape, "reference_templates", "no_semantic_vision", "本项已跳过。")
    plan = SP._bind_reference_templates({"images": []}, "p1", scrape, "gallery")

    quality = plan["quality"]
    assert quality["score"] == 90                       # 未扣分
    assert quality["vision_tier"] == 3
    assert quality["vision_tier_label"] == "本地 CV 度量"
    assert [i["severity"] for i in quality["issues"]] == ["info"]
    assert quality["skipped_analyses"][0]["stage"] == "reference_templates"


def test_visual_profile_lists_are_deduped():
    """supporting_palette 这种"给我五个颜色"的位置最容易吐重复值。

    实测 T3 出过 [白,白,红,红,黑]——生图的背景/承载面/辅助/强调/深中性五个槽位
    塌成三种颜色，整套图没了层次。
    """
    from app.services.listing import visual_profile as VP

    fallback = {"supporting_palette": [], "product_colours": [], "materials_and_finish": [],
                "fidelity_anchors": [], "natural_interactions": [], "scene_families": [],
                "visual_opportunities": [], "avoid": [], "category_family": "",
                "object_behavior": "", "form_and_scale": ""}
    got = VP._normalise_product_visual_profile(
        {"supporting_palette": ["#FFFFFF", "#ffffff", "#D42A2A", "#d42a2a", "#2A2A2A"]}, fallback)
    assert got["supporting_palette"] == ["#FFFFFF", "#D42A2A", "#2A2A2A"]   # 保序、首现胜出


def test_skip_notes_are_deduped():
    """同一步骤重复记录只留一条——一次生成里同一个原因不该刷屏。"""
    from app.services.listing import visual_profile as VP

    scrape: dict = {}
    VP._note_skipped_analysis(scrape, "reference_templates", "a", "第一次")
    VP._note_skipped_analysis(scrape, "reference_templates", "b", "第二次")
    assert len(VP._analysis_notes(scrape)) == 1


def test_vision_payload_reads_the_settings_passed_in(monkeypatch):
    """必须按入参解析，不能绕过去读全局配置——同步预演/测试都走显式 settings。"""
    from app.core import hub_settings
    from app.services.ivyea_agent_service import _agent_vision_payload

    monkeypatch.setattr(hub_settings, "get", lambda *a, **k: "SHOULD-NOT-BE-READ")
    got = _agent_vision_payload({"vision_provider": "openai", "vision_api_key": "sk-x",
                                 "vision_model": "gpt-4o"})
    assert got["model"] == "gpt-4o"


# ── agent 更新链路：装 release tag，不装 main ─────────────────────────────

def test_upgrade_agent_installs_the_release_tag_not_main(monkeypatch, tmp_path):
    """点「更新」必须装**最新 release tag**。

    旧实现回退 `git+…@main`：和「有新版本」的提示对不上（提示比的是 release
    tag），还会把未发布代码推给用户。发行流水线 release.yml 早就刻意拒绝回退
    main，更新链路却一直在这么干。
    """
    from app.services import ivyea_agent_service as svc

    steps: list[list[str]] = []
    monkeypatch.delenv("IVYEA_AGENT_REF", raising=False)
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/usr/bin/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/usr/bin/python3")
    monkeypatch.setattr(svc, "_installed_agent_version", lambda py: "1.12.0")
    monkeypatch.setattr(svc, "latest_agent_version", lambda: "v1.13.1")
    monkeypatch.setattr(svc, "start_local_service", lambda: {"ok": True})
    # `ivyea self update` 失败 → 走 pip 回退分支，正是要盯的那条
    monkeypatch.setattr(svc, "_run_step",
                        lambda cmd, timeout=300.0: steps.append(cmd) or {"cmd": " ".join(cmd[:3]),
                                                                         "returncode": 1, "stdout": "", "stderr": "x"})
    svc.upgrade_agent()

    pip_steps = [c for c in steps if "pip" in " ".join(c)]
    assert pip_steps, steps
    flat = " ".join(pip_steps[0])
    assert "@v1.13.1" in flat, flat
    assert "@main" not in flat, flat
    # 版本之间会新增依赖（1.13.0 加了 Pillow / rapidocr）；--no-deps 会让升级
    # "成功"但新功能装完即坏，且坏得很安静。
    assert "--no-deps" not in flat, flat


def test_upgrade_agent_aborts_when_release_unresolved(monkeypatch):
    """解析不出 release 时中止，绝不悄悄退回 main。"""
    from app.services import ivyea_agent_service as svc

    monkeypatch.delenv("IVYEA_AGENT_REF", raising=False)
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/usr/bin/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/usr/bin/python3")
    monkeypatch.setattr(svc, "latest_agent_version", lambda: "")

    res = svc.upgrade_agent()
    assert res["ok"] is False
    assert res["error"] == "agent_release_unresolved"


def test_upgrade_agent_honours_an_explicit_ref(monkeypatch):
    """IVYEA_AGENT_REF 仍然是逃生门（回滚 / 装未发布分支自测）。"""
    from app.services import ivyea_agent_service as svc

    steps: list[list[str]] = []
    monkeypatch.setenv("IVYEA_AGENT_REF", "v1.9.9")
    monkeypatch.setattr(svc, "_find_ivyea_cli", lambda: "/usr/bin/ivyea")
    monkeypatch.setattr(svc, "_venv_python", lambda cli: "/usr/bin/python3")
    monkeypatch.setattr(svc, "_installed_agent_version", lambda py: "1.12.0")
    monkeypatch.setattr(svc, "latest_agent_version", lambda: "v1.13.1")
    monkeypatch.setattr(svc, "start_local_service", lambda: {"ok": True})
    monkeypatch.setattr(svc, "_run_step",
                        lambda cmd, timeout=300.0: steps.append(cmd) or {"cmd": "x", "returncode": 1,
                                                                         "stdout": "", "stderr": ""})
    svc.upgrade_agent()
    assert any("@v1.9.9" in " ".join(c) for c in steps), steps
