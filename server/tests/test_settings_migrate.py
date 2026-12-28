"""模型配置收成三槽：老用户正好只配了被下线的那一个，也要照常能用。"""
from __future__ import annotations

import json

import pytest

from app.core import hub_settings as hs
from app.core import settings_migrate as mg


@pytest.fixture(autouse=True)
def _tmp(monkeypatch, tmp_path):
    from app.core import secret_env
    from app.core.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    return tmp_path


def _write(p, **kw):
    (p / "hub_settings.json").write_text(json.dumps(kw), encoding="utf-8")


def test_apimart_default_becomes_the_image_slot(_tmp):
    _write(_tmp, apimart_key="sk-a", apimart_base="https://relay/v1")
    mg.run()
    c = hs.load()
    assert (c["image_base_url"], c["image_api_key"], c["image_model"]) == ("https://relay/v1", "sk-a", "gpt-image-2")


def test_custom_image_endpoint_is_kept_and_borrowed_key_is_copied(_tmp):
    _write(_tmp, apimart_key="sk-a", image_base_url="https://mine/v1", image_model="flux")
    mg.run()
    c = hs.load()
    assert (c["image_base_url"], c["image_api_key"], c["image_model"]) == ("https://mine/v1", "sk-a", "flux")


@pytest.mark.parametrize("old,want", [
    ({"vision_provider": "siliconflow", "vision_api_key": "v", "vision_model": "Qwen-VL", "openai_api_key": "o"}, ("siliconflow", "v", "Qwen-VL")),
    ({"assistant_provider": "openrouter", "assistant_api_key": "a", "assistant_model": "t", "assistant_vision_model": "qwen-vl"}, ("openrouter", "a", "qwen-vl")),
    ({"openai_api_key": "o"}, ("openai", "o", "gpt-4o")),
    ({"assistant_provider": "openai", "assistant_api_key": "a", "assistant_model": "gpt-4o-mini"}, ("openai", "a", "gpt-4o-mini")),
    ({"assistant_provider": "deepseek", "assistant_api_key": "a", "assistant_model": "deepseek-chat"}, ("", "", "")),
])
def test_vision_accounts_move_to_the_vision_slot(_tmp, old, want):
    _write(_tmp, **old)
    mg.run()
    c = hs.load()
    assert (c["vision_provider"], c["vision_api_key"], c["vision_model"]) == want


def test_runs_once_and_never_overwrites_later_edits(_tmp):
    _write(_tmp, apimart_key="sk-a")
    mg.run()
    hs.save({"image_base_url": "", "image_api_key": ""})        # 用户后来自己清空了
    mg.run()
    assert hs.load()["image_api_key"] == ""


def test_old_values_stay_on_disk_for_rollback_but_are_invisible(_tmp):
    _write(_tmp, apimart_key="sk-a", assistant_api_key="as", text_ai_providers="deepseek")
    mg.run()
    hs.save({"sorftime_key": "s"})
    raw = json.loads((_tmp / "hub_settings.json").read_text(encoding="utf-8"))
    assert raw["apimart_key"].startswith("enc:") and raw["text_ai_providers"] == "deepseek"
    assert not set(hs.RETIRED) & set(hs.visible()) and "models_migrated" not in hs.visible()
    hs.save({"assistant_api_key": "新写的"})
    assert hs.legacy()["assistant_api_key"] == "as"             # 下线的键不收写入


def test_env_only_account_still_works(_tmp, monkeypatch):
    from app.core import secret_env
    monkeypatch.setattr(secret_env, "get", lambda name, default="": {"APIMART_KEY": "sk-env"}.get(name, default))
    _write(_tmp)
    mg.run()
    assert hs.load()["image_api_key"] == "sk-env"


@pytest.mark.parametrize("ready,old,want", [
    (False, {"assistant_provider": "deepseek", "assistant_api_key": "a", "assistant_model": "m"}, ("deepseek", "a", "m")),
    (False, {"deepseek_api_key": "d"}, ("deepseek", "d", "deepseek-flash")),
    # agent 在命令行里配好了：不许换掉它
    (True, {"assistant_provider": "deepseek", "assistant_api_key": "a"}, ("", "", "")),
    # 主脑已经配了：不动
    (False, {"ivyea_agent_provider": "zhipu", "ivyea_agent_api_key": "z", "assistant_provider": "deepseek", "assistant_api_key": "a"}, ("zhipu", "z", "")),
])
def test_brain_is_adopted_only_when_there_is_none(_tmp, ready, old, want):
    _write(_tmp, **old)
    mg.run()
    mg.adopt_brain(ready)
    c = hs.load()
    assert (c["ivyea_agent_provider"], c["ivyea_agent_api_key"], c["ivyea_agent_model"]) == want


def test_text_has_one_outlet_and_failure_says_where_to_go(monkeypatch):
    import asyncio

    from app.services import ai_synthesis_service as ai
    from app.services.agent_backends import registry

    async def dead(*a, **k):
        raise RuntimeError("HTTP 402 余额不足")
        yield ""
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    monkeypatch.setattr(registry.get("ivyea"), "generate", dead)
    assert ai._text_provider_chain() == ["ivyea"]
    with pytest.raises(RuntimeError, match="余额不足.*系统配置"):
        asyncio.new_event_loop().run_until_complete(ai.generate_text("x"))


@pytest.mark.parametrize("old", ["assistant", "deepseek", "apimart", ""])
def test_old_reviewer_names_mean_the_main_brain(monkeypatch, old):
    """老默认值就是 ivyea-agent,deepseek,assistant：升级后不能让复核全部按不通过处理。"""
    import asyncio

    from app.services import lingxing_operate as op
    seen = []

    async def gen(p, prompt):
        seen.append(p)
        return '{"approve": true, "risk_score": 0.1, "reasons": "ok"}'
    from app.services import ai_synthesis_service
    from app.services.agent_backends import registry
    monkeypatch.setattr(ai_synthesis_service, "generate_text_provider", gen)
    monkeypatch.setattr(registry, "current_id", lambda: "ivyea")
    r = asyncio.new_event_loop().run_until_complete(op._one_review("风控", "看看", {}, old))
    assert seen == ["ivyea"] and r["approve"] is True
    # 换了全局智能体，老配置（= 主脑）跟着走
    seen.clear()
    monkeypatch.setattr(registry, "current_id", lambda: "claude")
    asyncio.new_event_loop().run_until_complete(op._one_review("风控", "看看", {}, old))
    assert seen == ["claude"]


def test_missing_reviewer_fails_closed_instead_of_being_replaced(monkeypatch):
    import asyncio

    from app.services import lingxing_operate as op

    async def gen(p, prompt):
        raise RuntimeError("连不上")
    from app.services import ai_synthesis_service
    monkeypatch.setattr(ai_synthesis_service, "generate_text_provider", gen)
    r = asyncio.new_event_loop().run_until_complete(op._one_review("风控", "看看", {}, "ivyea-agent"))
    assert r["approve"] is False and r["provider"] == "none"


def test_agent_bootstrap_cannot_bypass_rejected_migration(_tmp, monkeypatch):
    from app.services import ivyea_agent_service as svc
    _write(_tmp, assistant_provider="deepseek", assistant_api_key="legacy")
    before = hs._path().read_bytes()
    mg.run()
    hs._path().write_bytes(before)
    mg.run()
    monkeypatch.setattr(svc, "availability", lambda: {
        "available": True, "health": {"model": {"model": "x", "key_status": "missing:key"}}})
    payloads = []
    monkeypatch.setattr(svc, "sync_model_settings", lambda: payloads.append(svc._agent_provider_payload(hs.load())))
    svc.ensure_available()
    assert hs._path().read_bytes() == before and payloads == [None]


@pytest.mark.parametrize("op", ["adopted", "already_ready", "before", "configured"])
def test_cleared_or_skipped_brain_never_reuses_retired_credentials(_tmp, op):
    _write(_tmp, assistant_provider="deepseek", assistant_api_key="legacy")
    mg.run()
    checkpoint = hs._path().read_bytes()
    if op == "adopted":
        assert mg.adopt_brain(False)
    if op == "already_ready":
        assert not mg.adopt_brain(True)
    if op == "configured":
        hs.save({"ivyea_agent_provider": "other", "ivyea_agent_api_key": "current"})
    if op != "already_ready":
        hs.save({"ivyea_agent_provider": "", "ivyea_agent_api_key": ""})
    mg.run()
    assert not mg.adopt_brain(False) and not hs.load()["ivyea_agent_api_key"]
    hs._path().write_bytes(checkpoint)
    assert not mg.adopt_brain(False) and not hs.load()["ivyea_agent_api_key"]


def test_unverified_receipt_cannot_authorize_brain_adoption(_tmp):
    from app.core import audit
    from contextlib import closing
    import sqlite3
    _write(_tmp, deepseek_api_key="legacy")
    mg.run()
    with closing(sqlite3.connect(audit._db_path())) as db:
        db.execute("DELETE FROM audit_log")
        db.commit()
    mg.run()
    assert not mg.adopt_brain(False) and not hs.load()["ivyea_agent_api_key"]


def test_concurrent_adoption_only_one_winner(_tmp):
    from concurrent.futures import ThreadPoolExecutor
    _write(_tmp, deepseek_api_key="legacy")
    mg.run()
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sum(pool.map(mg.adopt_brain, [False] * 3)) == 1


def test_agent_requires_explicit_unconfigured_health(_tmp, monkeypatch):
    from app.services import ivyea_agent_service as svc
    _write(_tmp, deepseek_api_key="legacy")
    mg.run()
    calls = []
    monkeypatch.setattr(svc, "sync_model_settings", lambda: calls.append(True))
    assert not svc.adopt_legacy_brain({"available": True, "health": {}})
    assert not calls and not hs.load()["ivyea_agent_api_key"]
    assert svc.adopt_legacy_brain({"available": True, "health": {"model": {"key_status": "missing:key"}}})
    assert calls == [True] and hs.load()["ivyea_agent_api_key"] == "legacy"


def test_interrupted_adoption_intent_is_not_replayed(_tmp, monkeypatch):
    from app.core import audit
    _write(_tmp, deepseek_api_key="legacy")
    mg.run()

    def interrupted(*_):
        raise OSError("synthetic")

    with monkeypatch.context() as patch:
        patch.setattr(hs, "_persist", interrupted)
        assert not mg.adopt_brain(False)
    mg.run()
    assert not mg.adopt_brain(False) and not hs.load()["ivyea_agent_api_key"]
    claims = [item for item in audit.query() if item["action"] == "legacy_brain"]
    assert len(claims) == 1 and claims[0]["outcome"] == "pending"
