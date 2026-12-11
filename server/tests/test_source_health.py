"""数据源健康 + 2026-12 Sorftime 接口变更的修复。

钉住的是：
  * CONTRACT 登记表和代码里真实的 Sorftime 调用一致（新加调用不登记就红）——表不会过期；
  * 登记表对 2026-12 的真实接口清单（tests/fixtures/sorftime_tools_2026-12.json）没有问题；
    接口下线 / 参数不认了 / 新增必填 都能比出来；
  * 两种趋势的新平铺格式解析得出来，老格式也还认；拿到了数据却解析成空会记成「格式变了」；
  * 漂移记一次、同一接口解析成功就消失；同一问题 24 小时只推一次通知；
  * 关键词竞争度改用首页坑位竞争；选品「按大类找」把名称换成类目树里的标识；
  * 文案的竞品数据去掉 doc 再截断；收件箱出一条「接口变了」。
"""
from __future__ import annotations

import ast
import asyncio
import json
import pathlib
from contextlib import asynccontextmanager

import pytest

from app.services import market_traffic_service as mts
from app.services import source_canary as sc
from app.services import source_health as sh
from app.services.watchlist import asins as watch_asins, market as watch_market, store  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOLS = json.loads((ROOT / "tests/fixtures/sorftime_tools_2026-12.json").read_text(encoding="utf-8"))
#: 不是 Sorftime 的数据源（工具名同名也不算）
_OTHER_SOURCES = ("sif_service", "sellersprite", "custom_source", "lingxing", "mcp_client")


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch):
    p = sh._path()
    if p.exists():
        p.unlink()
    sent = []
    from app.services import notify

    async def send(event, title, body="", **kw):
        sent.append((event, title, body))
        return True
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(notify, "send_sync", lambda event, title, body="", **kw: sent.append((event, title, body)))
    yield sent
    if p.exists():
        p.unlink()


# ── 契约登记表 ───────────────────────────────────────────────────────────────

def _dict_keys(node):
    """字面量字典里写死的键。``{**a, "type": …}`` 只取看得见的 type —— 展开的那部分另有地方登记。"""
    if not isinstance(node, ast.Dict):
        return None
    keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
    return keys or None


def _calls():
    """扫 app/ 下所有 Sorftime 调用：(工具, 常量参数集合, 文件)。参数不是字面量字典的跳过参数比对。

    认三种写法：``_safe_call(client, "工具", {…})`` / ``_call(…)``、统一报告引擎的 ``s.call("工具", {…})``、
    以及它批量调用时的 ``("工具", {…})`` 元组（``s.many([...])``）。只认工具名在 tools/list 或登记表里的，
    所以别处同名的 call() / 二元组不会误报。"""
    names = {t["name"] for t in TOOLS} | set(sh.CONTRACT)
    out = []
    for f in sorted((ROOT / "app").rglob("*.py")):
        if any(x in f.name for x in _OTHER_SOURCES):
            continue
        rel = f.relative_to(ROOT).as_posix()
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Tuple) and len(n.elts) == 2 and isinstance(n.elts[0], ast.Constant) \
                    and n.elts[0].value in names and isinstance(n.elts[1], ast.Dict):
                out.append((n.elts[0].value, _dict_keys(n.elts[1]), rel))
                continue
            if not isinstance(n, ast.Call):
                continue
            fn = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            if fn not in ("_safe_call", "_call", "call"):
                continue
            idx = next((i for i, a in enumerate(n.args) if isinstance(a, ast.Constant) and isinstance(a.value, str)
                        and a.value in names), None)
            if idx is None:
                continue
            params = _dict_keys(n.args[idx + 1]) if idx + 1 < len(n.args) else None
            out.append((n.args[idx].value, params, rel))
    return out


def test_every_sorftime_call_is_registered():
    calls = _calls()
    assert len(calls) > 30
    missing = sorted({(t, f) for t, _, f in calls if t not in sh.CONTRACT})
    assert not missing, f"这些 Sorftime 调用没登记进 source_health.CONTRACT：{missing}"
    unregistered = sorted({(t, p, f) for t, ps, f in calls if ps for p in ps - sh.CONTRACT[t]["params"]})
    assert not unregistered, f"这些参数没登记进 CONTRACT：{unregistered}"


def test_contract_matches_live_tool_list():
    assert sh.diff_contract(TOOLS) == []


def test_contract_diff_finds_gone_renamed_and_required():
    tools = json.loads(json.dumps(TOOLS))
    tools = [t for t in tools if t["name"] != "category_tree"]
    pr = next(t for t in tools if t["name"] == "product_reviews")
    pr["inputSchema"]["properties"].pop("page")
    kd = next(t for t in tools if t["name"] == "keyword_detail")
    kd["inputSchema"]["required"] = ["keyword", "keyword_support_site", "date"]
    keys = {p["key"] for p in sh.diff_contract(tools)}
    assert keys == {"contract:category_tree:gone", "contract:product_reviews:param:page",
                    "contract:keyword_detail:required:date"}


def test_check_contract_records_and_notifies_once(monkeypatch, _fresh_state):
    tools = [t for t in TOOLS if t["name"] != "category_tree"]

    async def fake(_s):
        return tools
    monkeypatch.setattr(sc, "_tools_list", fake)
    r = asyncio.run(sc.check_contract())
    assert [p["tool"] for p in r["problems"]] == ["category_tree"]
    asyncio.run(sc.check_contract())
    assert len(_fresh_state) == 1 and _fresh_state[0][0] == "connection.failed"
    assert "category_tree" in _fresh_state[0][2] and "按大类找" in _fresh_state[0][2]
    st = sh.status()
    assert st["problems"][0]["kind"] == "contract" and st["problems"][0]["where"]


def test_contract_fetch_failure_is_error_not_problem(monkeypatch, _fresh_state):
    async def boom(_s):
        raise RuntimeError("401 key invalid")
    monkeypatch.setattr(sc, "_tools_list", boom)
    r = asyncio.run(sc.check_contract())
    assert r["problems"] == [] and "401" in r["error"]
    assert _fresh_state == []


# ── 趋势解析 ─────────────────────────────────────────────────────────────────

def test_keyword_trend_flat_and_legacy():
    flat = {"doc": {}, "data": {"keyword": "x", "search_volume_trend": ["202103", "137797", "202104", "-1", "202105", "1200"]}}
    assert mts.parse_keyword_trend(flat) == [("2021-03-01", 137797.0), ("2021-05-01", 1200.0)]
    legacy = {"search_volume_trend": ["2024-05 search volume 144680", "2024年06月搜索量1500"]}
    assert mts.parse_keyword_trend(legacy) == [("2024-05-01", 144680.0), ("2024-06-01", 1500.0)]


def test_product_trend_flat_daily_and_legacy():
    monthly = {"doc": {}, "data": {"asin": "B0X", "type": 1, "data": ["202507", -1, "202508", 182, "202509", 870]}}
    assert mts.parse_product_trend(monthly) == [("2025-08-01", 182.0), ("2025-09-01", 870.0)]
    daily = {"doc": {}, "data": {"asin": "B0X", "type": 1, "data": [20261101, 11869, 20261102, 11860]}}
    assert mts.parse_product_trend(daily) == [("2026-11-01", 11869.0), ("2026-11-02", 11860.0)]
    assert mts.parse_product_trend("2024年05月=1802,2024年06月=1641") == [("2024-05-01", 1802.0), ("2024-06-01", 1641.0)]


def test_unparseable_answer_is_drift_then_recovers(_fresh_state):
    assert mts.parse_keyword_trend({"doc": {}, "data": {"search_volume_trend": {"new": "shape"}}}) == []
    st = sh.status()
    assert [(p["tool"], p["kind"]) for p in st["problems"]] == [("keyword_trend", "drift")]
    assert len(_fresh_state) == 1
    mts.parse_keyword_trend({"doc": {}, "data": {"search_volume_trend": ["202501", "10"]}})
    assert sh.status()["problems"] == []


def test_empty_answer_is_not_drift():
    assert mts.parse_product_trend({"doc": {}, "data": {}}) == []
    assert mts.parse_product_trend(None) == []
    assert sh.status()["problems"] == []


# ── 关键词竞争度 ─────────────────────────────────────────────────────────────

def test_fp_competition():
    d = {"doc": {}, "data": {"pit_competition_of_fp": ["总坑位,732,298,2.46", "自然位,439,184,2.39"]}}
    assert sc.fp_competition(d) == 59.3
    assert sc.fp_competition({"doc": {}, "data": {"pit_competition_of_fp": ["Total slots,10,10,1"]}}) == 0.0
    assert sc.fp_competition({"doc": {}, "data": {}}) is None


# ── 选品：大类名 → 标识 ──────────────────────────────────────────────────────

TREE = {"doc": {}, "data": [{"category_name": "Kitchen & Dining", "node_id": "kitchen", "children": []},
                            {"category_name": "Home & Kitchen", "node_id": "home-garden", "children": []},
                            {"category_name": "Sports & Outdoors", "node_id": "sporting-goods", "children": []}]}


def _selection(monkeypatch, answers):
    from app.services.selection import source_sorftime
    calls = []

    async def call(_c, tool, args, _i=1):
        calls.append((tool, dict(args)))
        return tool, answers.get(tool, {"doc": {}, "data": []}), None
    monkeypatch.setattr(source_sorftime.st, "_safe_call", call)
    return source_sorftime.SorftimeSelection(object()), calls


@pytest.mark.parametrize("q,slug", [("Kitchen & Dining", "kitchen"), ("kitchen & dining", "kitchen"),
                                    ("sporting-goods", "sporting-goods"), ("Sports", "sporting-goods")])
def test_top_node_resolves(monkeypatch, q, slug):
    sel, _ = _selection(monkeypatch, {"category_tree": TREE})
    assert asyncio.run(sel.top_node_id(q, "US")) == (slug, None)


def test_top_node_ambiguous_or_unknown(monkeypatch):
    sel, _ = _selection(monkeypatch, {"category_tree": TREE})
    slug, err = asyncio.run(sel.top_node_id("kitchen", "US"))
    assert slug == "kitchen" and err is None          # 标识精确命中优先
    slug, err = asyncio.run(sel.top_node_id("Toys", "US"))
    assert slug == "" and "Sports & Outdoors" in err


def test_discover_top_passes_slug(monkeypatch):
    sel, calls = _selection(monkeypatch, {"category_tree": TREE})
    asyncio.run(sel.discover("top", "Kitchen & Dining", "US", {}, pages=1))
    assert ("category_search_from_top_node", {"amz_site": "US", "top_node": "kitchen", "page": 1}) in calls


# ── 文案的竞品数据 ───────────────────────────────────────────────────────────

def test_copywriting_competitor_drops_doc():
    from app.services.listing import copywriting as cw
    detail = {"doc": {"title": "x" * 5000}, "data": {"asin": "B0X", "title": "Cam", "price": 9.9, "a_plus": "y" * 5000}}
    assert cw._compact_competitor("product_detail", detail) == {"asin": "B0X", "title": "Cam", "price": 9.9}
    kws = {"doc": {"k": "z" * 999}, "data": [{"keyword": f"k{i}", "monthly_search_volume": i, "exposure_position": 1}
                                             for i in range(30)]}
    out = cw._compact_competitor("competitor_product_keywords", kws)
    assert len(out) == 15 and out[0] == {"keyword": "k0", "monthly_search_volume": 0}


# ── 收件箱 / 定时 ────────────────────────────────────────────────────────────

def test_inbox_item(monkeypatch):
    from app.services import inbox_service
    monkeypatch.setattr(sh, "configured", lambda source="sorftime": True)
    assert inbox_service._source_health() == []
    sh.drift("sorftime", "product_trend", "销量走势解析为空")
    items = inbox_service._source_health()
    assert len(items) == 1 and items[0]["level"] == "warn" and items[0]["link"] == "/hub-settings"
    assert "销量走势解析为空" in items[0]["title"]


T0 = 1_800_000_000.0


def test_tick_runs_contract_daily_canary_only_when_enabled(monkeypatch):
    from app.core import hub_settings
    ran = []

    async def contract(_s="sorftime"):
        ran.append("contract")
        state = sh._load()
        sh._src(state, "sorftime")["contract"] = {"checked_at": T0, "problems": []}
        sh._save(state)

    async def canary(_s="sorftime"):
        ran.append("canary")
    monkeypatch.setattr(sh, "configured", lambda source="sorftime": True)
    monkeypatch.setattr(sc, "check_contract", contract)
    monkeypatch.setattr(sc, "run_canary", canary)
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: False if k == "source_canary_enabled" else d)
    assert asyncio.run(sc.tick(now=T0)) == ["contract"]
    assert asyncio.run(sc.tick(now=T0 + 3600)) == []                 # 一天内不重复
    monkeypatch.setattr(hub_settings, "get", lambda k, d=None: True if k == "source_canary_enabled" else d)
    assert asyncio.run(sc.tick(now=T0 + sh.CONTRACT_EVERY_S + 1)) == ["contract", "canary"]


def test_tick_does_nothing_without_key(monkeypatch):
    monkeypatch.setattr(sh, "configured", lambda source="sorftime": False)
    assert asyncio.run(sc.tick()) == []


def test_canary_checks_cover_every_sample():
    checks = sc._canary_checks({"asin": "B0X", "keyword": "k", "node": "1", "site": "US"})
    tools = [t for t, _, _ in checks]
    assert {"product_trend", "keyword_trend", "keyword_detail", "category_products", "product_reviews"} <= set(tools)
    for tool, args, _ in checks:
        assert set(args) <= sh.CONTRACT[tool]["params"], tool


def test_canary_end_to_end_with_fake_client(monkeypatch):
    """用 2026-12 的真实返回形状跑一遍金丝雀：全部能解析 → 0 个问题；把趋势改回空 → 报出来。"""
    from app.services import sorftime_service as st_mod
    answers = {
        "common_usage_query": {"doc": {}, "data": {"credit_left": 100}},
        "product_detail": {"doc": {}, "data": {"title": "Cam", "price": 9.9, "monthly_sales_volume": 10,
                                              "sub_category": [["Trail Cams", "3413551", 1]]}},
        "product_content": {"doc": {}, "data": {"main_image": ["https://m.media-amazon.com/images/I/71a.jpg"]}},
        "product_trend": {"doc": {}, "data": {"data": ["202501", 5]}},
        "product_reviews": {"doc": {}, "data": [{"title": "ok", "content": "good"}]},
        "competitor_product_keywords": {"doc": {}, "data": [{"keyword": "k"}]},
        "keyword_detail": {"doc": {}, "data": {"monthly_search_volume": "10", "cpc": "1.2",
                                              "pit_competition_of_fp": ["总坑位,10,5,2"]}},
        "keyword_trend": {"doc": {}, "data": {"search_volume_trend": ["202501", "10"]}},
        "keyword_search_results": {"doc": {}, "data": [{"asin": "B0X", "price": 9}]},
        "keyword_extends": {"doc": {}, "data": [{"keyword": "k2", "monthly_search_volume": 3}]},
        "category_products": {"doc": {}, "data": [{"asin": f"B0{i}", "main_image": ["https://x/a.jpg"]} for i in range(12)]},
        "category_report": {"doc": {}, "data": {"top100_monthly_sales_volume": 100, "category_products_price": [10]}},
        "category_trend": {"doc": {}, "data": ["2024-12=306590"]},
        "category_tree": {"doc": {}, "data": [{"category_name": "Home", "node_id": "home"}]},
    }

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        return tool, answers[tool], None

    async def samples(_c, site):
        return {"keyword": "k", "asin": "B0X", "node": "3413551", "site": site}
    monkeypatch.setattr(st_mod, "_make_client", client)
    monkeypatch.setattr(st_mod, "_safe_call", call)
    monkeypatch.setattr(sc, "_samples", samples)
    r = asyncio.run(sc.run_canary())
    assert r["error"] is None and r["problems"] == [], r["problems"]
    answers["product_trend"] = {"doc": {}, "data": {"data": {"changed": True}}}
    r = asyncio.run(sc.run_canary())
    assert [p["tool"] for p in r["problems"]] == ["product_trend"]


# ── 按日回填（category_report 区间 + product_trend 按日）──────────────────────

def test_daily_backfill_uses_windows_and_daily_trend(monkeypatch):
    from app.routers import home
    from app.services import category_service as cs
    from app.services import sorftime_service as st_mod
    seen = []

    @asynccontextmanager
    async def client():
        yield object()

    async def call(_c, tool, args, _i=1):
        seen.append((tool, dict(args)))
        return tool, {"doc": {}, "data": {"top100_monthly_sales_volume": 84363,
                                          "category_products_price": [82.14, 0, 339.99]}}, None

    async def resolve(_c, q, site):
        return "3413551", None, "nodeId", None      # 直接给 nodeId：解析不出类目名

    async def trend(asin, site, daily_from="", daily_to=""):
        assert daily_from and daily_to
        return [(daily_from, 11869.0), (daily_to, 10782.0)], None
    monkeypatch.setattr(st_mod, "_make_client", client)
    monkeypatch.setattr(st_mod, "_safe_call", call)
    monkeypatch.setattr(cs, "_resolve_node", resolve)
    monkeypatch.setattr(mts, "fetch_product_trend_series", trend)
    with store.connect() as conn:
        conn.execute("INSERT OR REPLACE INTO home_watch (id,asin,marketplace,kind,label,ts,data_source) "
                     "VALUES ('t1','B0WATCH001','US','own','',0,'sorftime')")
        conn.execute("INSERT OR REPLACE INTO home_market_node (mid,data_source,node_id,category_name,ts) "
                     "VALUES ('US:trail camera','sorftime','3413551','Game & Trail Cameras',0)")
    r = asyncio.run(home.market_daily_backfill(home.DailyBackfillReq(query="trail camera", category="3413551", days=3),
                                               _user="t"))
    assert r["error"] is None and r["filled"] == 3 and r["asin_daily"] == 2
    assert r["category_name"] == "Game & Trail Cameras"          # 沿用上次记下的名字，不覆盖成空
    windows = [a for t, a in seen if t == "category_report"]
    assert len(windows) == 3 and all(a["query_start"] < a["query_date"] for a in windows)
    with store.connect() as conn:
        rows = conn.execute("SELECT total_sales, avg_price FROM home_market_snapshot WHERE day=?",
                            (windows[0]["query_date"],)).fetchall()
    assert rows and rows[0]["total_sales"] == 84363 and rows[0]["avg_price"] == 82.14


def test_asin_pulse_image_from_cache_then_product_content(monkeypatch):
    from app.services import asin_pulse_service as ap
    calls = []

    async def call(_c, tool, args, _i=1):
        calls.append(tool)
        return tool, {"doc": {}, "data": {"main_image": ["https://m.media-amazon.com/images/I/9z.jpg"]}}, None
    monkeypatch.setattr(ap, "_safe_call", call)
    img = asyncio.run(ap._image_for(object(), "B0IMG00001", "US", "title"))
    assert img.endswith("9z.jpg") and calls == ["product_content"]
    img2 = asyncio.run(ap._image_for(object(), "B0IMG00001", "US", "title"))   # 第二次走本地缓存
    assert img2 == img and calls == ["product_content"]
    with store.connect() as conn:
        assert conn.execute("SELECT 1 FROM home_asin_image WHERE asin='B0IMG00001'").fetchone()
