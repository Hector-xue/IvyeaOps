"""Tool transport tests on an isolated warehouse. No model, subscription or supplier."""
import asyncio
import csv
import io
import json
from pathlib import Path
import runpy

import httpx
import pytest

from app.core import hub_settings, security
from app.core.config import settings
from app.main import app
from app.services import mcp_tokens
from app.services.agent_backends import codex, registry, tuning
from app.services.agent_backends.protocol import Detection
from app.services.bi import warehouse
from app.services.console_bridge import store
from app.services.shared_layer import business

QUERY = {"source": "api", "sids": "41", "start": "2026-11-08", "end": "2026-11-14"}
ORIGIN = "http://localhost:8001"


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr("app.main._ALLOWED", {ORIGIN})
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "isolated"))
    hub_settings.save({"bi_currency": "USD", "global_agent": "codex"})
    source = Path(__file__).resolve().parents[2] / "docs/qa-audit/checks/business_model.py"
    fixture = runpy.run_path(str(source))
    fixture["seed"](warehouse)
    from app.services import console_sessions
    console_sessions.init_db()
    mcp_tokens.init_db()
    cookie = security.issue_session("admin", "admin")
    cu = security.current_user.set(None)
    security.require_user_info(cookie)
    ck = security.current_session.set(security.session_digest(cookie))
    try:
        yield cookie, fixture["CASES"]
    finally:
        security.current_user.reset(cu)
        security.current_session.reset(ck)


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)


async def rpc(c, key, method, status=200, **params):
    res = await c.post("/api/mcp", headers={"Authorization": "Bearer " + key},
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    assert res.status_code == status, res.text
    if status == 200:
        return res.json()["result"]


async def call(c, key, name, args, *, error=False):
    result = await rpc(c, key, "tools/call", name=name, arguments=args)
    assert result["isError"] is error, result
    return json.loads(result["content"][0]["text"])


def test_read_scope_and_revocation(ledger):
    async def run():
        async with client() as c:
            old = mcp_tokens.issue("fixture", scopes=["read", "write"])["token"]
            assert not any(t["name"] == "bi_query" for t in (await rpc(c, old, "tools/list"))["tools"])
            await rpc(c, old, "tools/call", status=404, name="bi_query", arguments=QUERY)
            with business.console_access(False):
                key = business.handle()
                assert key
                notice = await c.post("/api/mcp", headers={"Authorization": "Bearer " + key},
                                      json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                assert notice.status_code == 202 and not notice.content
                from app.services.shared_layer.guide import for_external
                guide = for_external("")
                assert "只说明影响结论的缺口" in guide and "不列无关的内部工具名" in guide
                listing = {t["name"]: t for t in (await rpc(c, key, "tools/list"))["tools"]}
                names = set(listing)
                for tool in ("bi_query", "bi_status", "bi_margin_diagnosis", "ivyea_ops_read_result"):
                    assert listing[tool]["annotations"]["readOnlyHint"] is True
                assert "annotations" not in listing["keyword_strategy"]
                assert {"bi_query", "bi_margin_diagnosis", "keyword_strategy", "store_profit", "store_inventory",
                        "lingxing_dashboard", "lingxing_read", "lingxing_datasets", "bi_status",
                        "data_sources_local_report", "data_sources_local_advice", "data_sources_warehouse",
                        "ivyea_datasource_call", "ivyea_ops_read_result", "ivyea_ops_task"} <= names
                assert not {"ivyea_memory_save", "lingxing_operate", "bi_sync"} & names
                await rpc(c, key, "tools/call", status=401, name="ivyea_memory_save", arguments={})
                await rpc(c, key, "tools/call", status=404, name="lingxing_operate", arguments={})
                for args in ({"sid": 41}, {"sids": [41]}, {"end": False}, {"offset": True}):
                    await call(c, key, "bi_query", args, error=True)
                await call(c, key, "keyword_strategy", {"query": "fixture"}, error=True)
                await call(c, key, "keyword_strategy", {"job_id": "  "}, error=True)
                security.revoke_session(ledger[0])
                await rpc(c, key, "tools/list", status=401)
            await rpc(c, key, "tools/list", status=401)
    asyncio.run(run())


def test_original_fixture_and_wire_contract(ledger):
    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                total = (await call(c, key, "bi_query", QUERY))["result"]
                assert total["currency"] == "USD" and total["complete_days"] == 7
                assert (total["prev"]["totals"]["amount"], total["totals"]["amount"]) == (1960, 1680)
                assert (total["prev"]["totals"]["volume"], total["totals"]["volume"]) == (98, 84)
                assert total["movers"]["down"][0]["amount_delta"] == -560
                row, = (await call(c, key, "bi_query", dict(QUERY, view="asin", q="B00000002B")))["result"]["rows"]
                assert row["volume_up_profit_down"] and row["predict_gross_profit_delta"] == -84
                assert (row["spend"], row["ad_sales_amount"]) == (168, 504)
                for k, want in {"acos": 1/3, "tacos": .2, "roas": 3, "refund_rate": 1/3, "return_rate": 1/6,
                                "tacos_prev": .3, "ad_sales_share": .6, "ad_sales_share_prev": .9,
                                "return_rate_prev": .25, "margin_prev": .2, "margin": 1/30}.items():
                    assert row[k] == pytest.approx(want)
                m = (await call(c, key, "bi_margin_diagnosis", QUERY))["result"]
                assert (m["profit_prev"], m["profit"]) == (252, 168)
                assert m["delta_pts"] == pytest.approx(-20/7)
                assert (await call(c, key, "lingxing_datasets", {}))["result"]
                for name in ("data_sources_warehouse", "bi_status"):
                    assert (await call(c, key, name, {}))["ok"]
                for name in ("store_inventory", "store_profit", "lingxing_dashboard"):
                    result = await call(c, key, name, {"source": "web"}, error=True)
                    assert not result["ok"]
                await call(c, key, "data_sources_local_report", {"kind": "keywords_7d"}, error=True)
                total_reply = await call(c, key, "bi_query", QUERY)
                rid = total_reply["truncated"]["result_id"]
                page = await call(c, key, "ivyea_ops_read_result", {"result_id": rid, "path": "series", "limit": 3})
                assert len(page["rows"]) == 3 and page["next_offset"] == 3
            with business.console_access(False):
                await call(c, business.handle(), "ivyea_ops_read_result", {"result_id": rid}, error=True)
            await rpc(c, key, "tools/list", status=401)
            c.cookies.set(settings.session_cookie_name, ledger[0])
            api = (await c.get("/api/bi/table", params=QUERY)).json()
            assert {x["asin"]: x["amount"] for x in api["rows"]} == {"B00000001A": 840, "B00000002B": 840}
            csv_text = (await c.get("/api/bi/export", params=QUERY)).content.decode("utf-8-sig")
            assert sum(float(r["销售额（USD）"]) for r in csv.DictReader(io.StringIO(csv_text))) == 1680
    asyncio.run(run())


def test_local_analysis_discovery_argument_correction_and_cursors(ledger):
    from app.services.bi import query
    from app.services.shared_layer.guide import for_external

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                guide = for_external("")
                assert "bi_query" in guide and "bi_margin_diagnosis" in guide
                listing = {t["name"]: t for t in (await rpc(c, key, "tools/list"))["tools"]}
                props = listing["bi_query"]["inputSchema"]["properties"]
                assert set(props["sort"]["enum"]) == query.SORTABLE
                assert set(props["view"]["enum"]) == query.DIMS | {"overview"}
                assert "bi_query" in listing["bi_status"]["description"]
                for invalid in ({"sids": [41]}, {"sid": 41}, {"view": "daily"}, {"offset": -1}):
                    rejected = await call(c, key, "bi_query", {**QUERY, **invalid}, error=True)
                    assert "result" not in rejected and "sids" in rejected["hint"]
                result = await call(c, key, "bi_query", QUERY)
                archive = result["truncated"]
                assert {"series", "prev.series", "stores"} <= archive["paths"].keys()
                assert archive["paths"]["series"] == 7
                pointer = {"result_id": archive["result_id"], "path": "series", "limit": 3}
                page = await call(c, key, "ivyea_ops_read_result", pointer)
                assert page["next_read"] == {**pointer, "offset": 3}
                seen = list(page["rows"])
                while page["next_offset"] is not None:
                    page = await call(c, key, "ivyea_ops_read_result", page["next_read"])
                    seen.extend(page["rows"])
                assert "next_read" not in page and len(seen) == 7
                assert sum(r["amount"] for r in seen) == result["result"]["totals"]["amount"]
                invalid = await call(c, key, "ivyea_ops_read_result",
                                     dict(pointer, path="result.series"), error=True)
                assert "rows" not in invalid and "path" in invalid["hint"]
                details = await call(c, key, "bi_query", {**QUERY, "view": "asin", "limit": 1})
                assert details["next_query"] == {**QUERY, "view": "asin", "limit": 1, "offset": 1,
                                                 "report_currency": "USD"}
                last = await call(c, key, "bi_query", details["next_query"])
                assert "next_query" not in last
                assert details["result"]["rows"][0]["asin"] != last["result"]["rows"][0]["asin"]

    asyncio.run(run())


def test_sparse_zero_warning_survives_large_result(ledger):
    warehouse.save_stores([{"sid": 79, "name": "Sample", "country": "US"}])
    for day in range(1, 15):
        warehouse.replace_day(79, f"2026-11-{day:02}", "USD",
                              [{"asin": "B000000001", "amount": 0, "volume": 0}])

    async def run():
        async with client() as c:
            with business.console_access(False):
                reply = await call(c, business.handle(), "bi_query", {**QUERY, "sids": "79"})
                assert "truncated" in reply and "领星 API" in reply["result"]["source_warning"]
                assert reply["result"]["totals"]["amount"] == 0

    asyncio.run(run())


def test_console_adapter_transport_only(ledger, monkeypatch):
    """Scripted CLI events test wiring, never scored as autonomous reasoning."""
    assert registry.current_id() == "codex"
    backend = registry.current()
    monkeypatch.setattr(registry, "detect", lambda k: Detection(k, "Codex", ready=True))
    monkeypatch.setattr(backend, "_binary", lambda: "fixture-codex")
    monkeypatch.setattr(backend, "tuning", lambda *a, **kw: tuning.Options(
        levels=("max",), models={"fixture-model": ("max",)}))
    seen = []

    async def transport(run):
        assert run.argv[run.argv.index("-m")+1] == "fixture-model"
        assert 'model_reasoning_effort="max"' in run.argv
        assert "read-only" in run.argv
        key = run.env["IVYEA_OPS_MCP_TOKEN"]
        assert key not in str(run.argv) and ledger[1][len(seen)] in run.stdin_data.decode()
        if seen:
            assert "fixture-receipt-1" in run.stdin_data.decode()
        seen.append(key)
        async with client() as c:
            assert "tools" in (await rpc(c, key, "initialize"))["capabilities"]
            assert "bi_query" in {t["name"] for t in (await rpc(c, key, "tools/list"))["tools"]}
            result = await rpc(c, key, "tools/call", name="bi_query", arguments=QUERY)
            assert result["isError"] is False
        yield json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "id": "t", "status": "completed",
                          "server": "ivyea-ops", "tool": "bi_query", "arguments": QUERY, "result": result}})
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message",
                          "text": "fixture-receipt-" + str(len(seen))}})
        run.returncode = 0
        yield '{"type":"turn.completed"}'

    monkeypatch.setattr(codex.CliRun, "lines", transport)

    async def run():
        async with client() as c:
            c.cookies.set(settings.session_cookie_name, ledger[0])
            sid = ""
            for i, question in enumerate(ledger[1], 1):
                payload = {"message": "请查本机数据仓，领星 API 来源，店铺编号 41，2026-11-08 至 2026-11-14。" + question,
                           "model": "fixture-model", "reasoning_effort": "max", "session_id": sid}
                response = await c.post("/api/ivyea-agent/chat/stream", headers={"Origin": ORIGIN}, json=payload)
                assert response.status_code == 200, response.text
                frames = [json.loads(s[5:]) for s in response.text.splitlines() if s.startswith("data:")]
                sid = frames[0]["session_id"]
                assert frames[0]["reasoning_effort"] == "max"
                assert frames[-1]["text"] == f"fixture-receipt-{i}", frames
                assert store.session(sid)["agent"] == "codex"
                assert store.history(sid)[-1]["content"] == frames[-1]["text"]
                assert len(store.detail(sid)["steps"]) == i
                await rpc(c, seen[-1], "tools/list", status=401)
            assert len(set(seen)) == 3
    asyncio.run(run())


def test_unpublished_ledger_reconciles_all_pages(ledger):
    """Independent randomized holdout, including repeats, currency change and a missing day."""
    import random
    rng = random.SystemRandom()
    warehouse.save_stores([{"sid": 61, "name": "Same", "country": "US"},
                           {"sid": 62, "name": "Same", "country": "DE"}])
    oracle = {}
    for day in range(1, 15):
        lines = []
        for i in range(29):
            name = f"B{3000+i:09d}"
            sales = rng.randrange(8, 500)
            ad = rng.randrange(1, sales+1)
            units = rng.randrange(1, 14)
            spend = rng.randrange(0, 51)
            gross = rng.randrange(-20, 90)
            refunds = rng.randrange(0, units+1)
            line = dict.fromkeys(warehouse.SUM_METRICS, 0)
            line.update(asin=name, amount=sales, ad_sales_amount=ad, volume=units, spend=spend,
                        predict_gross_profit=gross, return_count=refunds, sessions_total=60,
                        clicks=9, impressions=201, buy_box_percentage=.93, ad_order_quantity=1)
            lines.append(line)
            totals = oracle.setdefault((name, day > 7), [0]*6)
            for idx, value in enumerate((sales, ad, units, spend, gross, refunds)):
                totals[idx] += value
        date = f"2026-11-{day:02}"
        warehouse.replace_day(61, date, "USD", lines)
        warehouse.replace_day(62, date, "CNY" if day == 5 else "USD", lines[:1])

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                args = {**QUERY, "sids": "61", "view": "asin", "limit": 29}
                seen = set()
                while True:
                    page = (await call(c, key, "bi_query", args))["result"]
                    assert page["prev_quality"] == page["quality"] == "complete"
                    for row in page["rows"]:
                        name = row["asin"]
                        assert name not in seen
                        seen.add(name)
                        for now, suffix in ((True, ""), (False, "_prev")):
                            sales, ad, units, spend, profit, refunds = oracle[name, now]
                            for k, expected in (("amount", sales), ("volume", units), ("ad_sales_share", ad/sales),
                                                ("predict_gross_profit", profit), ("refund_rate", refunds/units),
                                                ("margin", profit/sales), ("acos", spend/ad), ("tacos", spend/sales)):
                                assert row[k+suffix] == pytest.approx(expected)
                        assert row["volume_up_profit_down"] == (
                            oracle[name, True][2] > oracle[name, False][2] and
                            oracle[name, True][4] < oracle[name, False][4])
                    if page["next_offset"] is None:
                        break
                    assert page["next_offset"] == len(seen)
                    args["offset"] = len(seen)
                assert len(seen) == 29
                mixed = (await call(c, key, "bi_query", {**QUERY, "sids": "61,62", "view": "store"}))["result"]
                assert mixed["quality"] == "complete" and mixed["prev_quality"] != "complete"
                assert "2026-11-05" in mixed["prev_missing_dates"]
                assert all("margin_prev" not in item for item in mixed["rows"])
                assert {item["country"] for item in mixed["rows"]} == {"US", "DE"}
    asyncio.run(run())


def test_member_and_scheduled_scope(ledger, monkeypatch):
    from app.core import users
    member = {"id": 26, "email": "qa@example.invalid", "permissions": ["agents"], "status": "active", "role": "user"}
    monkeypatch.setattr(users, "get_by_id", lambda uid: member if uid == 26 else None)
    ck = security.current_session.set(security.session_digest(security.issue_session(26, "user")))
    cu = security.current_user.set(member)
    try:
        with business.console_access(True):
            row = business.resolve(business.handle())
            assert not {"bi_query", "store_profit", "data_sources_local_report"} & business.catalog(row).keys()
            assert not any(business.allow_shared(row, tool) for tool in
                           ("ivyea_ads_findings", "ivyea_memory_get", "ivyea_skill_read", "ivyea_datasource_call"))
            from app.services.shared_layer.guide import for_external
            guide = for_external("", skill="amazon/test")
            assert "bi_query" not in guide and "bi_status" not in guide
            assert all(name not in guide for name in ("ivyea_memory_search", "ivyea_skill_read", "ivyea_datasource"))
            member["permissions"] = []
            assert not business.resolve(business.handle())
    finally:
        security.current_session.reset(ck)
        security.current_user.reset(cu)
    with business.scheduled_access(security.current_user.get()):
        row = business.resolve(business.handle())
        assert row["scopes"] == "read"
        assert not business.allow_shared(row, "ivyea_datasource_call")
        assert "bi_query" in business.catalog(row) and "lingxing_read" not in business.catalog(row)


@pytest.mark.parametrize("source,tool", [("sorftime", "keyword_detail"), ("sellersprite", "asin_detail")])
def test_source_pages_are_scoped_to_one_turn(ledger, monkeypatch, source, tool):
    from contextlib import asynccontextmanager
    from app.services import custom_source_mcp, warehouse as cache
    from app.services.shared_layer import datasources

    @asynccontextmanager
    async def session(cfg):
        yield {}

    async def fetch(state, name, args):
        assert name == tool
        return {"rows": [{"rank": n, "value": "x" * 100} for n in range(1800)]}

    monkeypatch.setattr(datasources, "_config", lambda name: {"url": "https://fixture.invalid"})
    monkeypatch.setattr(cache, "for_source", lambda *args: None)
    monkeypatch.setattr(custom_source_mcp, "session", session)
    monkeypatch.setattr(custom_source_mcp, "call_tool", fetch)

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                out = await call(c, key, "ivyea_datasource_call", {"source": source, "tool": tool})
                assert (out["source"], out["tool"]) == (source, tool)
                args = {"result_id": out["truncated"]["result_id"], "path": "rows", "offset": 1798}
                page = await call(c, key, "ivyea_ops_read_result", args)
                assert [r["rank"] for r in page["rows"]] == [1798, 1799]
                assert page["total_rows"] == 1800 and page["next_offset"] is None
            with business.console_access(False):
                await call(c, business.handle(), "ivyea_ops_read_result", args, error=True)

    asyncio.run(run())

def test_other_currency_coverage_only_for_authorized_store_and_period(ledger):
    row = {"asin": "B00000052X", "amount": 87654, "currency": "CNY", "currency_evidence": "row"}
    for day in range(1, 16):
        warehouse.replace_day(52, f"2026-11-{day:02}", "CNY", [row])
    warehouse.replace_day(41, "2026-11-08", "CNY", [row], scopes={0: "obsolete"})

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()

                async def read(sids, **params):
                    return (await call(c, key, "bi_query", dict(QUERY, sids=sids, **params)))["result"]

                expected = [{"sid": 52, "currency": "CNY", "days": 7, "prev_days": 7}]
                hidden = await read("52")
                assert hidden["other_currency_coverage"] == expected and "当前报表币种" in hidden["note"]
                assert hidden["currency"] == "USD" and hidden["totals"]["amount"] is None
                assert hidden["quality"] == hidden["prev_quality"] == "missing"
                assert "87654" not in str(hidden) and "B00000052X" not in str(hidden)
                mixed = await read("41,52")
                assert mixed["other_currency_coverage"] == expected and mixed["quality"] == "partial"
                assert mixed["totals"]["amount"] == 1680 and "prev" not in mixed
                warehouse.replace_day(41, "2026-11-08", "USD", [])
                warehouse.mark_error(41, "2026-11-09", "USD", "fixture")
                assert "other_currency_coverage" not in await read("41")

                warehouse.replace_day(52, "2026-11-01", "CNY", [])
                warehouse.mark_error(52, "2026-11-14", "CNY", "fixture")
                warehouse.replace_day(52, "2026-11-13", "USD", [])
                filtered = await read("52", view="asin", q="NO_MATCH")
                assert not filtered["rows"] and "商品" in filtered["note"]
                assert filtered["other_currency_coverage"] == [
                    {"sid": 52, "currency": "CNY", "days": 5, "prev_days": 6},
                ]
    asyncio.run(run())


def test_summary_only_transport_and_private_archive(ledger, monkeypatch):
    """端到端使用真实权限、查询和临时存档。仅替换 CLI 输出，不对模型能力计分。"""
    import sys
    backend = registry.current()
    monkeypatch.setattr(registry, "detect", lambda k: Detection(k, "Codex", ready=True))
    monkeypatch.setattr(backend, "_binary", lambda: sys.executable)
    monkeypatch.setattr(codex, "_can_run_ephemeral", lambda *a: True)
    args = {k: v for k, v in QUERY.items() if k != "sids"}
    seen = []

    def masked(value):
        text = json.dumps(value)
        assert not any(term in text for term in ('"sid"', '"asin"', '"store"', '"sids"', 'Fixture41',
                       'B0000000', 'account_id', 'scope_id', 'actor_id', '"card"', 'seller_ref', 'item_name'))

    async def transport(run):
        assert "read-only" in run.argv and "--ephemeral" in run.argv
        assert "features.shell_tool=false" in run.argv
        key = run.env["IVYEA_OPS_MCP_TOKEN"]
        seen.append(key)
        async with client() as c:
            names = {spec["name"] for spec in (await rpc(c, key, "tools/list"))["tools"]}
            assert names == {"bi_query", "bi_margin_diagnosis", "bi_status", "ivyea_ops_read_result",
                             "ivyea_ops_task"}
            for name in ("lingxing_read", "ivyea_datasource_call", "ivyea_memory_search", "store_inventory"):
                await rpc(c, key, "tools/call", status=404, name=name, arguments={})
            for changes in ({"source": "web"}, {"view": "asin"}, {"sids": "41"}):
                await call(c, key, "bi_query", {**args, **changes}, error=True)
            status = await call(c, key, "bi_status", {"source": "api"})
            masked(status)
            assert status["result"]["coverage"]["rows"] == 42
            margin = await call(c, key, "bi_margin_diagnosis", args)
            masked(margin)
            assert margin["result"]["profit"] == (20 + 4 + 20) * 7
            result = await rpc(c, key, "tools/call", name="bi_query", arguments=args)
            reply = json.loads(result["content"][0]["text"])
            masked(reply)
            assert reply["result"]["totals"]["amount"] == 1680 + 9999 * 7
            assert reply["result"]["prev"]["totals"]["amount"] == 1960 + 9999 * 7
            # 脱敏后两周汇总可能不再超过预算。另查整月，确保真实经过分页存档。
            monthly = await call(c, key, "bi_query", {**args, "start": "2026-10-16"})
            masked(monthly)
            assert monthly["result"]["days"] == 30 and monthly["result"]["complete_days"] == 14
            rid = monthly["truncated"]["result_id"]
            page = await call(c, key, "ivyea_ops_read_result", {"result_id": rid, "path": "series", "limit": 2})
            masked(page)
            assert len(page["rows"]) == 2 and page["next_read"]["offset"] == 2
            await call(c, key, "ivyea_ops_read_result", {"result_id": rid, "path": "stores"}, error=True)
            for file in (settings.data_dir / "agent_results").rglob("*.json"):
                masked(json.loads(file.read_text(encoding="utf-8")))
        yield json.dumps({"type": "item.completed", "item": {"type": "mcp_tool_call", "id": "t",
                          "status": "completed", "server": "ivyea-ops", "tool": "bi_query",
                          "arguments": args, "result": result}})
        yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "summary-ok"}})
        run.returncode = 0
        yield '{"type":"turn.completed"}'

    monkeypatch.setattr(codex.CliRun, "lines", transport)

    async def run():
        async with client() as c:
            c.cookies.set(settings.session_cookie_name, ledger[0])
            payload = {"message": "帮我看下本周汇总", "local_summary_only": True, "plan_mode": True,
                       "use_tools": True, "approval": "none", "persist": False, "inject_retrieval": False}
            res = await c.post("/api/ivyea-agent/chat/stream", headers={"Origin": ORIGIN}, json=payload)
            assert res.status_code == 200 and "summary-ok" in res.text, res.text
            first = next(json.loads(s[5:]) for s in res.text.splitlines() if s.startswith("data:"))
            assert first["read_only"] and first["local_summary_only"]
            assert not store.session(first["session_id"])
            await rpc(c, seen[0], "tools/list", status=401)
            for change in ({"persist": True}, {"workspace": "hidden"}, {"inject_retrieval": True},
                           {"use_tools": False}, {"approval": "auto"}, {"local_summary_only": "true"},
                           {"system": "extra"}, {"ops_context": {"raw": 1}}, {"skill": "unknown"}):
                res = await c.post("/api/ivyea-agent/chat", headers={"Origin": ORIGIN}, json={**payload, **change})
                assert res.status_code == 422
            assert len(seen) == 1

            async def invented(run):
                yield json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "invented"}})
                run.returncode = 0
                yield '{"type":"turn.completed"}'

            monkeypatch.setattr(codex.CliRun, "lines", invented)
            res = await c.post("/api/ivyea-agent/chat/stream", headers={"Origin": ORIGIN}, json=payload)
            assert "invented" not in res.text and "汇总回执" in res.text
            from app.services.agent_backends import ops_port
            from app.services.agent_backends.protocol import SharedServer
            monkeypatch.setattr(ops_port, "shared_server", lambda *_: SharedServer("ops", "", "static"))
            res = await c.post("/api/ivyea-agent/chat/stream", headers={"Origin": ORIGIN}, json=payload)
            assert "未取得本轮只读汇总工具授权" in res.text and "invented" not in res.text
    asyncio.run(run())


def test_pending_duplicate_uses_single_receipt(ledger, monkeypatch):
    calls = []

    async def pending(*a, **kw):
        calls.append(1)
        return {"ok": True, "pending": True, "task_id": "deferred"}

    monkeypatch.setattr(business.ops, "call_tool", pending)

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                first = await call(c, key, "bi_query", QUERY)
                repeat = await call(c, key, "bi_query", dict(reversed(list(QUERY.items()))))
                assert first["task_id"] == repeat["task_id"] == "deferred"
                assert "ivyea_ops_task" in repeat["hint"] and len(calls) == 1
            with business.console_access(False):
                await call(c, business.handle(), "bi_query", QUERY)
                assert len(calls) == 2
    asyncio.run(run())


def test_invalid_bi_bridge_arguments_dont_change_scope(ledger):
    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                bad = await call(c, key, "bi_status", {"source": "web", "revision": "stale"}, error=True)
                assert "revision" in bad["hint"] and "result" not in bad
                for extra in ({"limit": True}, {"limit": 0}, {"offset": -1}, {"order": "invalid"},
                              {"sort": None}, {"source": None}, {"q": False}):
                    result = await business.ops.call_tool("bi_query", {**QUERY, "view": "asin", **extra})
                    assert not result["ok"] and result["status_code"] == 422
                page = await call(c, key, "bi_query", {**QUERY, "view": "asin", "limit": 1})
                assert page["next_query"]["report_currency"] == "USD"
                hub_settings.save({"bi_currency": "CNY"})
                more = await call(c, key, "bi_query", page["next_query"])
                assert more["result"]["currency"] == "USD" and len(more["result"]["rows"]) == 1

    asyncio.run(run())


def test_status_and_business_query_follow_the_same_explicit_preference(ledger):
    from app.services.data_gateway import store_scope

    async def run():
        async with client() as c:
            with business.console_access(False):
                key = business.handle()
                names = {s["name"]: s for s in (await rpc(c, key, "tools/list"))["tools"]}
                props = names["bi_status"]["inputSchema"]["properties"]
                assert "revision" not in props and "default" not in props["source"]
                store_scope.select(business.resolve(key)["ctx"].principal, "web")
                for name in ("bi_status", "bi_query"):
                    denied = await call(c, key, name, {}, error=True)
                    assert denied["status_code"] == 403 and "result" not in denied
                explicit = await call(c, key, "bi_status", {"source": "api"})
                assert explicit["result"]["coverage"]["rows"] == 42

    asyncio.run(run())
