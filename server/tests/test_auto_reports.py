"""自动化引擎：每个环节都要给出能用的结论。

钉住的是：「没数据 / 没问题 / 取数失败」三种分得开；数字对得上；动作能点、且执行的是存下来的那份；
和上次比得出新旧；用户改过提示词的任务不被引擎抢走。
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from contextlib import asynccontextmanager

import pytest

from app.core import hub_settings as hs
from app.core import secret_env
from app.core.config import settings
from app.main import app  # noqa: F401
from app.services import auto_reports as ar
from app.services import automation as auto
from app.services import automation_steps as steps
from app.services import schedules
from app.services.auto_reports import market, model, stores
from app.services.watchlist import asins as watch_asins, market as watch_market, store  # noqa: F401

ADMIN = {"id": "1", "email": "admin@x", "role": "admin", "permissions": []}


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        asyncio.set_event_loop(asyncio.new_event_loop())
        loop.close()


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    # 有的测试文件会重新加载 app.core.config：hub_settings 是调用时才取它的，两份都要换掉，
    # 不然这里 save 的值会留给后面的文件
    from app.core import config as live
    monkeypatch.setattr(live.settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    asyncio.set_event_loop(asyncio.new_event_loop())
    schedules.init_db()
    auto.invalidate()
    monkeypatch.setattr(auto, "_conn_states", lambda: {"ai": "ok", "lingxing": "ok", "market": "ok", "mail": "off"})
    monkeypatch.setattr(auto, "_tickets", lambda limit=300: [])
    from app.services.watchlist import asins
    monkeypatch.setattr(asins, "recent_alert_items", lambda *a: [])
    hs.save({"sorftime_key": "k"})


# ── 类目机会扫描 ─────────────────────────────────────────────────────────────

def _ext(kw, vol, g3=10, g12=5, acos="30", top3=22):
    return {"keyword": kw, "monthly_search_volume": vol, "recommended_cpc_bid": "1.20", "search_volume_growth_rate_3m": g3,
            "search_volume_growth_rate_6m": 20, "search_volume_growth_rate_12m": g12, "theoretical_acos_90d": acos,
            "share_click_rate": top3, "share_conversion_rate": 18, "seasonality": "x"}


def _serp(title, reviews, sales=500, asin="B0X"):
    return {"asin": asin, "title": title, "price": 25.0, "brand": "B", "rating": 4.2, "rating_count": reviews,
            "monthly_sales_volume": sales, "monthly_sales_volume_share_in_top100": "3.10%"}


@pytest.fixture
def sorftime(monkeypatch):
    from app.services import sorftime_service as sf
    calls, data = [], {"ext": [], "serp": {}, "err": None}

    @asynccontextmanager
    async def client():
        yield object()

    async def safe(_c, tool, args, _i=1):
        calls.append((tool, args["keyword"]))
        if data["err"]:
            return tool, None, data["err"]
        rows = data["ext"] if tool == "keyword_extends" else data["serp"].get(args["keyword"], [])
        return tool, {"doc": {}, "data": rows}, None
    monkeypatch.setattr(sf, "_make_client", client)
    monkeypatch.setattr(sf, "_safe_call", safe)
    monkeypatch.setattr(market, "_keywords", lambda: [{"kw": "trail camera", "mk": "US", "data": None}])
    monkeypatch.setattr(market, "_watch", lambda: [])
    data["calls"] = calls
    return data


def _ai(monkeypatch, answer):
    from app.services import ai_synthesis_service as ai
    seen = []

    async def gen(prompt, inject_retrieval=True):
        seen.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(ai, "generate_text", gen)
    return seen


def test_scan_gives_conclusion_numbers_and_buttons(sorftime, monkeypatch):
    sorftime["ext"] = [_ext("trail camera", 196733), _ext("trail camera no subscription", 7156, 428, 83), _ext("tiny", 300)]
    sorftime["serp"] = {"trail camera no subscription": [_serp("Trail Camera A", 21, 900, "B0NEW")] + [_serp("Trail Camera", 900)] * 10}
    seen = _ai(monkeypatch, 'ok ```json\n{"headline": "免订阅相机值得做", "picks": [{"kw": "Trail Camera No Subscription", "level": "high", '
                            '"why": "三个月涨 428%", "risk": "体量小", "do": "加监控"}, {"kw": "编的词", "why": "x"}]}\n```')
    rep = run(ar.run("category_scan", ar.Ctx()))
    assert rep["verdict"] == "act" and rep["headline"] == "免订阅相机值得做"
    kw = [i for i in rep["items"] if i["group"] == "机会词"]
    assert [i["title"] for i in kw] == ["trail camera no subscription"]          # 模型编的词进不来
    facts = {f["label"]: f["value"] for f in kw[0]["facts"]}
    assert facts["月搜索"] == "7,156" and facts["比2个月前"] == "+428%" and facts["新面孔"] == "1 个"
    assert kw[0]["actions"][0] == {"type": "call", "label": "加入关键词监控", "name": "home.add_keyword",
                                   "args": {"keyword": "trail camera no subscription", "marketplace": "US"}}
    fresh = [i for i in rep["items"] if i["group"] == "新面孔商品"]
    assert fresh[0]["actions"][0]["args"]["asin"] == "B0NEW"
    assert "tiny" not in seen[0]                                                 # 太小的词不浪费额度
    assert len(sorftime["calls"]) == 3


def test_scan_survives_model_failure_and_says_so(sorftime, monkeypatch):
    sorftime["ext"] = [_ext("good kw", 90000, 40, 30, "15")]
    sorftime["serp"] = {"good kw": [_serp("Good kw", 12)] * 8}
    _ai(monkeypatch, RuntimeError("模型挂了"))
    rep = run(ar.run("category_scan", ar.Ctx()))
    assert rep["items"] and any("规则评分" in n for n in rep["notes"])


def test_scan_three_empty_endings_are_different(sorftime, monkeypatch):
    _ai(monkeypatch, '{"headline": "今天没有值得动手的", "picks": []}')
    sorftime["ext"] = [_ext("saturated", 90000, -10, -40, "90")]
    sorftime["serp"] = {"saturated": [_serp("saturated thing", 9000)] * 20}
    assert run(ar.run("category_scan", ar.Ctx()))["verdict"] == "ok"
    sorftime["err"] = "keyword_extends: 额度用完"
    bad = run(ar.run("category_scan", ar.Ctx()))
    assert bad["verdict"] == "error" and "额度用完" in bad["headline"] and bad["fix_link"] == "settings:conn:market"
    monkeypatch.setattr(market, "_keywords", list)
    none = run(ar.run("category_scan", ar.Ctx()))
    assert none["verdict"] == "nodata" and none["fix_link"].startswith("/dashboard")


def test_off_topic_serp_does_not_count_as_easy():
    c = {**market.candidate(_ext("game camera", 99124)), "serp": market.serp_stats([_serp("SanDisk 512GB microSD", 50)] * 20, "game camera")}
    d = {**c, "serp": market.serp_stats([_serp("Game Camera 4K", 50)] * 20, "game camera")}
    assert c["serp"]["off_topic"] == 1.0 and market.score(c) < market.score(d) - 10


# ── 自有 Listing / 周报 ──────────────────────────────────────────────────────

def test_listing_diff_thresholds():
    a = {"title": "A", "image": "https://x/71AC._AC_SL1500_.jpg", "price": 27.19, "rating": 4.0, "review_count": 2021, "bsr": 1318,
         "bsr_category": "Hunting", "variations": 2}
    assert market.diff_listing(a, {**a, "image": "https://x/71AC._AC_UL320_.jpg", "price": 27.5, "bsr": 1500, "review_count": 2030}) == []
    d = {x["field"]: x for x in market.diff_listing(a, {**a, "title": "B", "image": "https://x/99ZZ._AC_.jpg", "price": 22.0, "rating": 3.8, "bsr": 4000})}
    assert set(d) == {"标题", "主图", "价格", "评分", "类目排名"} and d["价格"]["level"] == "high" and d["价格"]["to"] == "$22.00"
    assert market.diff_listing(a, {**a, "price": None})[0]["to"].startswith("没有价格")


def test_listing_watch_compares_with_last_run_not_last_snapshot(monkeypatch):
    now = time.time()
    base = {"title": "T", "price": 20.0, "rating": 4.0}
    snaps = [{**base, "ts": (now - 86400) * 1000}, {**base, "price": 15.0, "ts": (now - 3600) * 1000}, {**base, "price": 15.0, "ts": now * 1000}]
    monkeypatch.setattr(market, "_watch", lambda: [{"asin": "B01", "marketplace": "US", "kind": "own", "label": "伞"}])
    monkeypatch.setattr(market, "_snaps", lambda *a: snaps)

    async def rec(*a):
        return True
    monkeypatch.setattr(watch_asins, "record_asin_one", rec)
    rep = run(ar.run("listing_watch", ar.Ctx(prev={"at": now - 86000, "items": []})))
    assert rep["verdict"] == "act" and "价格" in rep["items"][0]["title"]        # 中间看板刷过一次，照样报得出来

    async def fail(*a):
        return False
    monkeypatch.setattr(watch_asins, "record_asin_one", fail)
    assert run(ar.run("listing_watch", ar.Ctx()))["verdict"] == "error"


def test_month_series_reads_flat_array():
    s = market.month_series({"data": {"search_volume_trend": ["202510", "100", "202511", "150"]}})
    assert s == [("202510", 100.0), ("202511", 150.0)]


# ── 广告 / 库存 ──────────────────────────────────────────────────────────────

@pytest.fixture
def lx(monkeypatch):
    monkeypatch.setattr(stores, "_need_lingxing", lambda: None)


def _board(**kw):
    base = {"by_store": [{"sid": 1, "store": "UK", "currency": "GBP", "spend": 0, "sales": 0, "clicks": 0, "target": {}}], "errors": [],
            "scope": {"skipped": []}, "totals": {"impressions": 0, "spend": 0}, "configured_campaigns": 3, "by_campaign": [], "anomalies": []}
    return {**base, **kw}


def _patch_board(monkeypatch, b):
    from app.services import ads_board_service as ads

    async def board(**kw):
        return b
    monkeypatch.setattr(ads, "board", board)


def test_ad_patrol_no_impressions_is_nodata_not_all_good(lx, monkeypatch):
    _patch_board(monkeypatch, _board())
    rep = run(ar.run("ad_patrol", ar.Ctx()))
    assert rep["verdict"] == "nodata" and "没有任何广告曝光" in rep["headline"] and "授权" in rep["fix"]
    _patch_board(monkeypatch, _board(errors=[{"sid": 1, "store": "UK", "failed": 9, "error": "令牌失效"}]))
    bad = run(ar.run("ad_patrol", ar.Ctx()))
    assert bad["verdict"] == "error" and "令牌失效" in bad["headline"]


def test_ad_patrol_lists_anomalies_and_wasted_terms_with_tickets(lx, monkeypatch):
    intent = {"op_type": "campaign_budget", "sid": 1, "target_id": "C1", "target_name": "雨伞", "cur_value": 20, "new_value": 17, "rationale": "止血"}
    st = {"sid": 1, "store": "UK", "currency": "GBP", "spend": 90.0, "sales": 10.0, "clicks": 100, "orders": 1, "acos": 9.0, "target": {}}
    _patch_board(monkeypatch, _board(by_store=[st], totals={"impressions": 9000, "spend": 90}, by_campaign=[{"sid": 1, "campaign_id": "C1", "currency": "GBP", "spend": 90}],
                                     anomalies=[{"code": "ads.acos_breach", "severity": "crit", "label": "ACOS 破位", "detail": "亏", "intent": intent,
                                                 "sid": 1, "store": "UK", "campaign_id": "C1", "name": "雨伞"}]))
    from app.services import lingxing_data as data

    async def fetch(ds, params, **kw):
        return {"rows": [{"currency": "GBP", "sales": 0, "campaign_id": "C1", "query": "broken umbrella", "clicks": 3, "cost": 2, "orders": 0},
                         {"currency": "GBP", "sales": 50, "campaign_id": "C1", "query": "good", "clicks": 30, "cost": 9, "orders": 4}]}
    monkeypatch.setattr(data, "fetch_dataset", fetch)
    rep = run(ar.run("ad_patrol", ar.Ctx(params={"days": 7})))
    t = {i["title"]: i for i in rep["items"]}
    assert t["雨伞 · ACOS 破位"]["actions"][0]["intent"] == intent
    w = next(i for k, i in t.items() if "broken umbrella" in k)
    assert "21 次点击 0 单" in w["title"] and w["actions"][0]["intent"]["match_type"] == "negativeExact"
    assert not any("good" in k for k in t) and "14.00 GBP" in rep["headline"]


def _row(**kw):
    return {"sid": 1, "store": "UK", "currency": "GBP", "msku": "S", "asin": "B", "name": "伞", "image": "", "fulfillable": 40, "inbound": 0,
            "daily_sales": 10.0, "cover_days": 4.0, "restock": 560, "status": "low", "dormant": False, "excess": 0, "age_181_365": 0,
            "age_365_plus": 0, "storage_next_month": None, "recommended_action": "", **kw}


def _inv(monkeypatch, rows, stores_=None, stale=""):
    from app.services import store_insights_service as si

    async def inv(**kw):
        live = [r for r in rows if not r["dormant"]]
        return {"rows": rows, "stores": stores_ or [{"sid": 1, "store": "UK"}], "stale": stale, "synced_at": "2026-11-01",
                "summary": {"dormant": len(rows) - len(live), "skus": len(live)}}
    monkeypatch.setattr(si, "inventory", inv)


def test_stock_alert(lx, monkeypatch):
    _inv(monkeypatch, [_row(), _row(msku="OK", status="ok", cover_days=90), _row(msku="OLD", status="excess", age_365_plus=30, storage_next_month=12.5),
                       _row(msku="GONE", dormant=True)])
    rep = run(ar.run("stock_alert", ar.Ctx(params={"warn_days": 21})))
    assert rep["headline"] == "1 个快断货，1 个压货" and rep["items"][0]["title"] == "S 还能卖 4 天" and rep["items"][0]["level"] == "high"
    _inv(monkeypatch, [_row(dormant=True)])
    assert run(ar.run("stock_alert", ar.Ctx()))["verdict"] == "nodata"
    _inv(monkeypatch, [], [{"sid": 1, "store": "UK", "error": "连不上"}])
    assert run(ar.run("stock_alert", ar.Ctx()))["verdict"] == "error"
    _inv(monkeypatch, [_row(status="ok", cover_days=90)], stale="令牌失效")
    ok = run(ar.run("stock_alert", ar.Ctx()))
    assert ok["verdict"] == "ok" and any("缓存" in n for n in ok["notes"])      # 用旧数据要照实说


@pytest.mark.parametrize("fulfillable,inbound,qty,late", [(40, 0, 860, True), (450, 0, 450, False), (900, 0, None, False)])
def test_restock_math(lx, monkeypatch, fulfillable, inbound, qty, late):
    """日均 10，覆盖 60 + 头程 30 = 900 件；最晚发货 = 还能卖 − 头程 − 安全。"""
    _inv(monkeypatch, [_row(fulfillable=fulfillable, inbound=inbound), _row(msku="NOVEL", daily_sales=None)])
    rep = run(ar.run("restock", ar.Ctx(params={"target_days": 60, "lead_days": 30, "safety_days": 7})))
    if qty is None:
        assert rep["verdict"] == "ok" and rep["items"] == []
    else:
        assert f"补 {qty} 件" in rep["items"][0]["title"] and ("今天就该发" in rep["items"][0]["title"]) is late
    assert any("推不出日均" in n for n in rep["notes"])


# ── 新旧、不再提醒、动作 ─────────────────────────────────────────────────────

def test_new_streak_gone_and_mute():
    one, two = model.item("a", "甲"), model.item("b", "乙")
    first = model.finish(model.report("act", "x", items=[one, two]), None, {})
    assert [i["streak"] for i in first["items"]] == [1, 1] and first["new_count"] == 0
    second = model.finish(model.report("act", "x", items=[model.item("a", "甲"), model.item("c", "丙")]), first, {})
    s = {i["id"]: i for i in second["items"]}
    assert s["a"]["streak"] == 2 and not s["a"]["is_new"] and s["c"]["is_new"] and second["gone"] == ["乙"] and second["new_count"] == 1
    third = model.finish(model.report("act", "x", items=[model.item("a", "甲")]), second, {"a": "甲"})
    assert third["verdict"] == "ok" and third["items"] == [] and third["muted"] == 1


def _task_with_report(actions, name="我的任务"):
    t = schedules.create_task(name=name, cron="0 7 * * *", prompt="看看", principal="admin@x", role="admin")
    rid = schedules._start_run(t["id"], "manual")
    rep = model.finish(model.report("act", "h", items=[model.item("i1", "x", actions=actions)]), None, {})
    schedules._finish_run(rid, t["id"], status="done", output="h", report=rep)
    return rid


def test_action_runs_the_stored_call_once(monkeypatch):
    from app.services import ivyea_ops_tools as tools
    got = []

    async def call(name, args, principal, **kw):
        got.append((name, args))
        return {"ok": True}
    monkeypatch.setattr(tools, "call_tool", call)
    rid = _task_with_report([model.call("加监控", "home.add_watch", asin="B01", marketplace="US", kind="competitor")])
    assert run(auto.do_action(rid, "i1", 0, ADMIN))["ok"]
    assert got == [("home.add_watch", {"asin": "B01", "marketplace": "US", "kind": "competitor"})]
    with pytest.raises(auto.StepError, match="做过"):
        run(auto.do_action(rid, "i1", 0, ADMIN))
    with pytest.raises(KeyError):
        run(auto.do_action(rid, "i1", 5, ADMIN))
    with pytest.raises(KeyError):
        run(auto.do_action(rid, "i1", 0, {"id": "9", "email": "u@x", "role": "user"}))    # 别人的报告


def test_ticket_action_needs_admin_and_goes_through_the_ticket_flow(monkeypatch):
    from app.services import lingxing_operate as op
    got = []

    async def mk(payload, source="manual"):
        got.append((payload, source))
        return {"id": "T1"}
    monkeypatch.setattr(op, "create_manual_ticket", mk)
    rid = _task_with_report([model.ticket("建工单", {"op_type": "negate_keyword", "sid": 1})])
    assert "focus=T1" in run(auto.do_action(rid, "i1", 0, ADMIN))["link"] and got[0][1] == "auto:report"


def test_agent_written_actions_are_checked_and_labelled_truthfully():
    text = ('有 2 个竞品降价，最要紧的是 B01\n\n正文。\n```ivyea-actions\n[{"label": "看一眼", "name": "home.remove_watch", "args": {"wid": "x"}},'
            '{"label": "发信", "name": "mail.send", "args": {}}, {"label": "停服务", "name": "monitor.stop", "args": {}}, {"label":"编的","name":"no.such"}]\n```')
    body, rep = steps.task_report(text, None)
    assert "ivyea-actions" not in body and rep["headline"].startswith("有 2 个竞品降价")
    assert [a["name"] for i in rep["items"] for a in i["actions"]] == ["home.remove_watch"]     # 对外动作、不开放的、编的都不给按钮
    assert "取消" in rep["items"][0]["why"] and "看一眼" not in rep["items"][0]["why"]            # 说的是真正要执行什么


def test_headline_skips_boilerplate():
    assert auto._headline("先说明引用口径：4 条证据……\n\n## 一、结论\n**trail camera 值得做**") == "trail camera 值得做"
    assert auto._headline("先说明引用口径：xx\n\n主词搜索量涨了 6%，值得看").startswith("主词搜索量")


# ── 任务怎么跑 ───────────────────────────────────────────────────────────────

def _old_steps():
    out = subprocess.run(["git", "show", "v1.13.14:server/app/services/automation.py"], capture_output=True, text=True, cwd=settings.root_dir)
    return out.stdout if out.returncode == 0 else ""


@pytest.mark.parametrize("name", list(steps._OLD_PROMPTS))
def test_untouched_old_task_uses_engine_and_edited_one_keeps_its_prompt(name):
    src = _old_steps()
    prompt = steps._OLD_PROMPTS[name]
    if src:
        ns: dict = {}
        body = src[src.index("_TOOLS_HINT ="):src.index("STEP_BY_ID =")].replace("List[Dict[str, str]]", "list").replace("List[Dict[str, Any]]", "list")
        exec(body, ns)      # noqa: S102 —— 拿上一版真实的模板逐字核对
        prompt = next(s["template"]["prompt"] for s in ns["STEPS"] if s.get("template", {}).get("name") == name)
    assert auto.engine_for({"name": name, "prompt": prompt}) == auto.TEMPLATE_NAMES[name]
    assert auto.engine_for({"name": name, "prompt": prompt + "另外看看加拿大站"}) == ""
    assert auto.engine_for({"name": "别的", "prompt": prompt}) == ""


def test_run_engine_saves_report_progress_and_survives_crash(monkeypatch):
    monkeypatch.setattr(schedules.settings, "admin_user", "admin@x")
    seen = {}

    async def ok(ctx):
        ctx.progress("第 1 步")
        seen["live"] = schedules.live(tid)
        return model.report("act", "有 1 件", items=[model.item("k", "t")])
    t = schedules.create_task(name="每日库存预警", cron="30 8 * * *", prompt=auto.STEP_BY_ID["stock_alert"]["template"]["prompt"],
                              principal="admin@x", role="admin")
    tid = t["id"]
    monkeypatch.setitem(ar.ENGINES, "stock_alert", ok)
    r = schedules.run_task_now(t)
    assert r["status"] == "done" and r["report"]["headline"] == "有 1 件" and seen["live"]["progress"] == "第 1 步" and schedules.live(tid) is None

    async def boom(ctx):
        raise ValueError("坏了")
    monkeypatch.setitem(ar.ENGINES, "stock_alert", boom)
    r = schedules.run_task_now(t)
    assert r["status"] == "error" and "坏了" in r["error"] and schedules.live(tid) is None
    assert schedules.last_report(tid)["headline"] == "有 1 件"          # 失败那次不当参照点


def test_only_one_run_at_a_time_and_stop(monkeypatch):
    monkeypatch.setattr(schedules.settings, "admin_user", "a")
    import threading
    gate = threading.Event()

    async def slow(ctx):
        gate.set()
        await asyncio.sleep(30)
    monkeypatch.setitem(ar.ENGINES, "stock_alert", slow)
    t = schedules.create_task(name="每日库存预警", cron="30 8 * * *", prompt=auto.STEP_BY_ID["stock_alert"]["template"]["prompt"], principal="a", role="admin")
    loop = asyncio.new_event_loop()
    th = threading.Thread(target=loop.run_forever, daemon=True)
    th.start()
    monkeypatch.setattr(schedules, "_main_loop", loop)
    try:
        w = threading.Thread(target=schedules.run_task_now, args=(t,))
        w.start()
        assert gate.wait(5)
        with pytest.raises(schedules.AlreadyRunning):
            schedules.run_task_now(t)
        assert schedules.stop(t["id"])
        w.join(5)
        assert schedules.list_runs(t["id"])[0]["status"] == "stopped"
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(5)


def test_interrupted_runs_do_not_stay_running_forever():
    t = schedules.create_task(name="x", cron="0 7 * * *", prompt="p", principal="a", role="admin")
    schedules._start_run(t["id"], "manual")
    assert schedules.recover_interrupted() == 1
    r = schedules.list_runs(t["id"])[0]
    assert r["status"] == "error" and "重启" in r["error"]


def test_notify_only_for_new_things_on_schedule(monkeypatch):
    from app.services import notify
    sent = []
    monkeypatch.setattr(notify, "send_sync", lambda ev, title, body="", level="info": sent.append((ev, title, body)))
    mk = lambda prev: model.finish(model.report("act", "1 件", items=[model.item("a", "甲")]), prev, {})     # noqa: E731
    first = mk(None)
    steps.after_report("stock_alert", "t", first, "manual")
    assert sent == []
    steps.after_report("stock_alert", "t", first, "scheduled")
    steps.after_report("stock_alert", "t", mk(first), "scheduled")      # 昨天那条还在，不重复响
    steps.after_report("stock_alert", "t", model.report("ok", "没事"), "scheduled")
    assert [s[0] for s in sent] == ["automation.report"]
    steps.after_report("stock_alert", "t", model.report("error", "没取到"), "scheduled")
    assert sent[-1][0] == "job.failed"


def test_configure_time_params_and_trial_run_before_enabling(monkeypatch):
    v = auto.configure("restock", at="07:30", weekday=1, params={"lead_days": 45}, principal="admin@x")
    assert v["when"] == "每周一 07:30" and {p["key"]: p["value"] for p in v["params"]}["lead_days"] == 45
    assert v["state"] == "stopped"                       # 改时间不会顺手把它启用
    with pytest.raises(auto.StepError, match="1 到 120"):
        auto.configure("restock", params={"lead_days": 999})
    with pytest.raises(auto.StepError):
        auto.configure("restock", at="25:00")
    started = []
    monkeypatch.setattr(schedules, "run_task_now", lambda task, trigger: started.append(task["name"]))
    run(auto.run_now("stock_alert", principal="admin@x"))
    assert auto.step_detail("stock_alert")["state"] == "stopped"


def test_run_views_give_the_whole_conclusion(monkeypatch):
    """以前接口把五千字砍到前 300 字，正好全是开场白。"""
    t = schedules.create_task(name="长报告", cron="0 7 * * *", prompt="p", principal="admin@x", role="admin")
    rid = schedules._start_run(t["id"], "manual")
    text = "先说明引用口径：一堆话。\n\n主词在涨，值得看。\n" + "正文" * 3000
    body, rep = steps.task_report(text, None)
    schedules._finish_run(rid, t["id"], status="done", output=body, report=rep)
    v = auto.run_detail(rid, principal="admin@x")
    assert v["headline"] == "主词在涨，值得看。" and len(v["text"]) > 5000
    with pytest.raises(KeyError):
        auto.run_detail(rid, principal="other@x", is_admin=False)


def test_store_conclusions_are_admin_only(monkeypatch):
    monkeypatch.setattr(auto, "_facts_report", lambda s, c: model.report("ok", "11 家店 99 万销售额"))
    hs.save({"bi_sync_enabled": True})
    data = json.dumps(auto.overview(principal="u@x", force=True, is_admin=False), ensure_ascii=False)
    assert "99 万" not in data


def test_lingxing_advisory_failure_is_not_no_data(monkeypatch):
    from app.services import lingxing_automation as la
    from app.services import lingxing_data as data
    from app.services import lingxing_service as gw

    async def fetch(ds, params=None, **kw):
        raise gw.LingXingError("令牌失效")
    monkeypatch.setattr(data, "fetch_dataset", fetch)
    problems: list = []
    assert run(la._collect([1, 2], 2, 40, problems)) == [] and problems
    rep = auto._lx_report({"id": "x", "status": "failed", "error": "领星取数失败 2 次"})
    assert rep["verdict"] == "error"
    assert auto._lx_report({"id": "x", "status": "done", "metrics": [], "scope": {"sids": [1]}})["verdict"] == "nodata"
    p = {"sid": 1, "campaign_id": "C1", "campaign_name": "雨伞", "action": "decrease_budget", "current": {"daily_budget": 20},
         "proposed": {"daily_budget": 16}, "rationale": "ACOS 高", "risk": "low"}
    ok = auto._lx_report({"id": "x", "status": "done", "metrics": [{}], "proposals": [p, {**p, "action": "keep"}]})
    assert len(ok["items"]) == 1 and ok["items"][0]["actions"][0]["intent"]["new_value"] == 16


def test_history_reports_are_cached_even_when_force_refreshing(monkeypatch):
    """预热每 30 分钟 force 一次，曾把两周历史全部强拉，三个月打了 50 万次接口。"""
    from app.services import ads_board_service as ads
    from app.services import lingxing_data as data
    seen = []

    async def fetch(ds, params, **kw):
        seen.append((kw["force"], kw["ttl"]))
        return {"rows": []}
    monkeypatch.setattr(data, "fetch_dataset", fetch)
    for age in (0, 1, 3, 10):
        run(ads._daily_rows(1, "2026-11-01", age=age, force=True, errors=[]))
    assert [f for f, _ in seen] == [True, True, False, False] and seen[3][1] == 7 * 86400 and seen[2][1] == 6 * 3600


def test_scan_pick_keeps_its_marketplace(sorftime, monkeypatch):
    """同一个词在两个站点都是候选：AI 写了站点就用那个站点的数据和按钮；没写站点又分不清，就不认。"""
    monkeypatch.setattr(market, "_keywords", lambda: [{"kw": "trail camera", "mk": "US", "data": None},
                                                      {"kw": "trail camera", "mk": "UK", "data": None}])
    sorftime["ext"] = [_ext("cam no sub", 7156, 428, 83), _ext("solar cam", 9000, 60, 40)]
    seen = _ai(monkeypatch, '{"headline": "x", "picks": [{"kw": "cam no sub", "mk": "UK", "level": "high", "why": "a"},'
                            ' {"kw": "solar cam", "why": "b"}]}')
    rep = run(ar.run("category_scan", ar.Ctx()))
    assert '"mk": "UK"' in seen[0] and '"mk": "US"' in seen[0]                   # AI 看得到站点
    kw = [i for i in rep["items"] if i["group"] == "机会词"]
    assert [i["title"] for i in kw] == ["cam no sub"]                           # 没写站点、两站都有的不认
    assert kw[0]["actions"][0]["args"]["marketplace"] == "UK"
    assert "marketplace=UK" in json.dumps(kw[0]["actions"][-1])                 # 「看这个词」也去英国站


def test_restock_safety_zero_is_respected(lx, monkeypatch):
    """安全库存页面上允许填 0：不能被 `or 7` 改回 7 天。"""
    _inv(monkeypatch, [_row(fulfillable=450, inbound=0)])
    rep = run(ar.run("restock", ar.Ctx(params={"target_days": 60, "lead_days": 30, "safety_days": 0})))
    assert any("再留 0 天安全库存" in n for n in rep["notes"])


def test_zero_review_sellers_count_as_fresh_and_missing_reviews_are_neutral():
    rows = [_serp("Game Camera", 0, 300, "B0ZERO")] + [_serp("Game Camera", 900)] * 9
    st = market.serp_stats(rows, "game camera")
    assert st["fresh"] == 1 and st["fresh_rows"][0]["asin"] == "B0ZERO"       # 0 条评论是真的 0
    blank = market.serp_stats([{**_serp("Game Camera", 0), "rating_count": None}] * 10, "game camera")
    assert blank["median_reviews"] is None and blank["fresh"] == 0
    c = market.candidate(_ext("game camera", 50000))
    few = market.score({**c, "serp": market.serp_stats([_serp("Game Camera", 5)] * 10, "game camera")})
    unknown = market.score({**c, "serp": blank})
    assert unknown < few                                                         # 不知道评论数 ≠ 门槛最低


@pytest.mark.parametrize("stale", ["", "授权状态待确认"])
def test_unknown_or_stale_stock_never_generates_advice(lx, monkeypatch, stale):
    row = _row(restock=None) if stale else _row(inbound=None, restock=None, status="unknown")
    _inv(monkeypatch, [row], stale=stale)
    for report in ("stock_alert", "restock"):
        result = run(ar.run(report, ar.Ctx()))
        assert not result["items"] and "健康" not in result["headline"]
        assert result["verdict"] != "error" and "库存" in result["headline"]
