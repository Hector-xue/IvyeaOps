"""「全部已接的」（报告页数据源下拉第一项，ADR-0072）。

选它 = 默认那家出报告，其余已接的按统一口径核对核心指标；选某一家 = 只用那一家、不做交叉验证。
选品、关键词策略在后端认这个值（cross_source.ALL）；市场调研 / 打法推荐由页面展开成 cross_sources。
"""
from __future__ import annotations

import pytest

from app.services import cross_source
from app.services.selection import source_choice, sources

_FOUR = [
    {"id": "sorftime", "label": "Sorftime", "modes": ["keyword", "asin"]},
    {"id": "sellersprite", "label": "卖家精灵", "modes": ["keyword", "asin"]},
    {"id": "custom:helium10", "label": "Helium 10", "modes": ["keyword", "asin"]},
    {"id": "custom:xydc-mcp", "label": "西柚", "modes": ["keyword"]},
]


@pytest.fixture
def four(monkeypatch):
    monkeypatch.setattr(cross_source, "configured", lambda surface="market": [dict(x) for x in _FOUR])


def test_is_all_and_ids_put_primary_first_by_label(four):
    assert cross_source.is_all("all") and cross_source.is_all(" ALL ") and not cross_source.is_all("sorftime")
    assert not cross_source.is_all("") and not cross_source.is_all(None)
    assert cross_source.all_ids("keyword") == ["sorftime", "sellersprite", "custom:helium10", "custom:xydc-mcp"]
    # 选品 / 关键词策略的 id 叫 helium10，这边是 custom:helium10：按名字对上，不按 id 写特例
    assert cross_source.all_ids("keyword", first_label="Helium 10")[0] == "custom:helium10"
    assert "custom:xydc-mcp" not in cross_source.all_ids("asin")          # 这个模式下出不了可比数的不算
    assert cross_source.all_note(1) and not cross_source.all_note(2)


def test_selection_all_option_and_cross_wanted(four, monkeypatch):
    monkeypatch.setattr(sources, "primary", lambda: "sorftime")
    row = source_choice.all_option()
    assert row["id"] == "all" and row["label"] == "全部已接的" and row["ready"] is True
    assert row["cross"] == 4 and row["primary_label"] == "Sorftime"
    # 没选（老接口 / 老页面）和「全部已接的」要交叉验证；选了某一家不要
    assert source_choice.cross_wanted(None) and source_choice.cross_wanted("") and source_choice.cross_wanted("all")
    assert not source_choice.cross_wanted("sorftime") and not source_choice.cross_wanted("helium10")
    assert source_choice.pick("all") == "sorftime"


def test_selection_all_option_greyed_with_one_source(monkeypatch):
    monkeypatch.setattr(cross_source, "configured", lambda surface="market": [dict(_FOUR[0])])
    monkeypatch.setattr(sources, "primary", lambda: "sorftime")
    row = source_choice.all_option()
    assert row["ready"] is False and "两家以上" in row["note"]


def test_keyword_strategy_all_resolves_primary(monkeypatch):
    from app.services.insight import keyword_sources
    from app.services.insight import keywords as K
    monkeypatch.setattr(keyword_sources, "default_ready", lambda: "helium10")
    p = K._validate({"query": "trail camera", "mode": "keyword", "source": "all"})
    assert p["source"] == "helium10" and p["cross_all"] is True
    p = K._validate({"query": "trail camera", "mode": "keyword", "source": "sorftime"})
    assert p["source"] == "sorftime" and p["cross_all"] is False
    kind = __import__("app.services.insight.jobs", fromlist=["KINDS"]).KINDS["keyword_strategy"]
    assert "cross" in [k for k, _ in kind.steps]


def test_keyword_sources_default_ready(monkeypatch):
    from app.services.insight import keyword_sources as KS
    states = {"sorftime": False, "helium10": True, "xiyou": True}
    for sid, src in KS.SOURCES.items():
        monkeypatch.setattr(src, "ready", (lambda ok: (lambda: (ok, "" if ok else "没配")))(states.get(sid, False)))
    assert KS.default_ready() == "helium10"
    states["sorftime"] = True
    for sid, src in KS.SOURCES.items():
        monkeypatch.setattr(src, "ready", (lambda ok: (lambda: (ok, "")))(states.get(sid, False)))
    assert KS.default_ready() == "sorftime"


def test_playbook_keeps_cross_sources():
    from app.services.insight import playbook as P
    p = P._validate({"query": "yoga mat", "mode": "keyword", "cross_sources": ["sellersprite", "", "custom:helium10"]})
    assert p["cross_sources"] == ["sellersprite", "custom:helium10"]
    assert P._validate({"query": "yoga mat"})["cross_sources"] == []
