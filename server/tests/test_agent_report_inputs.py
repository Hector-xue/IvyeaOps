"""DATA-020、DAT-09。原始 CSV、临时仓库、程序 Bot 与巡视输入边界。"""

from io import BytesIO
from types import SimpleNamespace

import pytest
from ivyea_agent import ops_bridge

from app.core.config import settings
from app.core.errors import ServiceError
from app.core.security import ADMIN_ID
from app.services import report_currency, schedules, warehouse
from app.services.bots import patrol, prompts as bot_prompts, roster, runner
from app.services.bots.sources import operations
from app.services.data_gateway import member, report_file, shop_reports, store_boards
from app.services.data_gateway.cache import policy

OWNER = {"id": ADMIN_ID, "role": "admin", "email": "ops@example.invalid"}
PERIOD = ["2025-01-06", "2025-01-12"]
PROFIT = {"店铺": "模拟甲", "站点": "US", "ASIN": "B0QA000001", "币种": "USD", "销售额": 100,
          "毛利": 0, "广告费": 0}
AD = {"店铺": "模拟甲", "站点": "US", "活动编号": "111", "广告活动": "模拟甲", "币种": "USD",
      "花费": 60, "销售额": 0, "点击量": 40, "订单": 0, "展示量": 1000, "广告类型": "SP", "状态": "已启用"}


@pytest.fixture
def rev(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(warehouse, "enabled", lambda: True)
    return member.connect_browser(shop_reports.LX, "fixture", actor="admin", cap=None, on_demand=False, previous="")


def upload(rev, columns=()):
    raw = ["广告活动,店铺,站点,花费,销售额,展示量,点击量,订单",
           "甲,模拟甲,US,8.25,25.10,800,13,1", "乙,模拟甲,US,11.75,74.90,200,12,4"]
    for column in columns:
        raw = [line + "," + field for line, field in zip(raw, column)]
    csv = BytesIO(("\n".join(raw) + "\n").encode("utf-8-sig"))
    return report_file.ingest(rev, "campaign", SimpleNamespace(file=csv, filename="campaign.csv"))


@pytest.mark.parametrize("codes", [None, ("", ""), ("USD", ""), ("USD", "CAD"), ("USD", "USD"), ("CNY", "CNY")])
def test_campaign_import_and_reopen(rev, codes):
    saved = upload(rev, columns=[("币种", *codes)] if codes else [])
    assert saved["imported"] == 2 and saved["skipped"] == 0
    raw = shop_reports.snapshot(rev, "campaign")
    assert raw["origin"] == "import" and [r["ads_cost"] for r in raw["rows"]] == [8.25, 11.75]
    assert [r.get("currency", "") for r in raw["rows"]] == list(codes or ("", ""))
    board = store_boards.read(rev, "ads")
    assert board["campaign_count"] == 2
    totals = board["totals"]
    assert (totals["orders"], totals["clicks"], totals["impressions"], totals["ctr"], totals["cvr"]) == (
        5, 25, 1000, .025, .2)
    actual = tuple(totals[k] for k in ("spend", "sales", "acos", "roas", "cpc"))
    if codes and all(codes) and len(set(codes)) == 1:
        assert board["quality"] == "complete" and set(board["by_currency"]) == {codes[0]}
        assert actual == (20, 100, .2, 5, .8)
    else:
        assert actual == (None,) * 5
        if not codes or not all(codes):
            assert board["quality"] == "partial" and board["missing_fields"]["currency"] == (codes or ("", "")).count("")
        else:
            assert board["mixed_currency"]
            assert board["by_currency"]["USD"]["spend"] == 8.25
            assert board["by_currency"]["CAD"]["spend"] == 11.75


def test_duplicate_currency_headers_preserve_good_snapshot(rev):
    upload(rev, [("币种", "USD", "USD")])
    before = shop_reports.snapshot(rev, "campaign")
    with pytest.raises(ServiceError, match="重复"):
        upload(rev, [("币种", "USD", "USD"), ("currency", "CAD", "CAD")])
    assert shop_reports.snapshot(rev, "campaign") == before


@pytest.mark.parametrize("code", ["", "USD", "CAD"])
def test_report_declaration_is_local_to_one_account(code):
    first = {"seller_id": 1, "currencyCode": "USD", "data": [{"cost": 8.25}]}
    second = {"seller_id": 2, "data": {"currency": code, "list": [{"cost": 11.75}]}}
    rows = report_currency.merge_reports([first, second])["data"]
    assert [r["seller_id"] for r in rows] == [1, 2]
    assert [r.get("currency", "") for r in rows] == ["USD", code]
    assert report_currency.strict_sum(rows, "cost") == (20 if code == "USD" else None)
    assert first["data"] == [{"cost": 8.25}] and second["data"]["list"] == [{"cost": 11.75}]


@pytest.mark.parametrize("data", [
    [{"currency": "CAD", "cost": 20}],
    {"currency": "CAD", "list": [{"cost": 20}]},
    {"currency": "USD", "list": [{"currencyCode": "CNY", "cost": 20}]},
])
def test_conflicting_header_and_line_rejected(data):
    with pytest.raises(ValueError, match="币种"):
        report_currency.merge_reports([{"currency": "USD", "data": data}])


@pytest.fixture
def prompts(monkeypatch, rev):
    schedules.init_db()
    sent = []

    async def analyze(bot, system, prompt):
        sent.append(prompt)
        return '{"summary": "仅核对报表", "suggestions": []}'

    monkeypatch.setattr(roster, "build", lambda: [{"kind": "agent", "id": "local", "ready": True, "primary": True}])
    monkeypatch.setattr(runner, "generate", analyze)
    return sent


async def inspect_report(tool):
    import json
    response = await runner.run_program(OWNER, tool, {"source": "web"}, jti="fixture")
    # 模型收到的 JSON 文本应保留空值、质量标记和来源。
    wire = json.loads(ops_bridge.to_text(response))
    assert wire == response
    patrol.save_settings(OWNER, {"sensors": [tool], "source": "web"})
    run = await patrol.run_once(patrol.memory.owner_key(OWNER))
    assert run == patrol.runs(OWNER)[0]
    return wire, run


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["毛利", "广告费", None])
async def test_real_zero_and_unknown_in_tool_and_patrol(rev, prompts, missing):
    record = dict(PROFIT)
    if missing:
        del record[missing]
    shop_reports.save(rev, "settlement", [record], period=PERIOD)
    reply, run = await inspect_report("store_profit")
    result = reply["result"]
    row = result["rows"][0]
    assert result["source"] == "web"
    assert (row["profit"], row["margin"]) == ((None, None) if missing == "毛利" else (0, 0))
    assert (row["ads_cost"], row["tacos"]) == ((None, None) if missing == "广告费" else (0, 0))
    if missing:
        assert result["quality"] == "partial" and result["missing_fields"]
        assert not prompts and run["error"] and not run["suggestions"]
        with pytest.raises(operations.SourceError):
            await operations.scan(operations.check({"rule": "profit"}))
    else:
        assert result["quality"] == "complete" and not run["error"]
        assert len(prompts) == 1 and "B0QA000001" in prompts[0]
        jobs, _ = await operations.scan(operations.check({"rule": "profit"}))
        assert not jobs


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["mixed", "stale", "missing", "revoked", "unsettled", "good"])
async def test_ads_report_to_patrol_and_task_source(rev, prompts, monkeypatch, fault):
    if fault != "missing":
        campaign = {**AD, "归因窗口": "7天", "归因状态": "归因中" if fault == "unsettled" else "已结清"}
        rows = [campaign]
        if fault == "mixed":
            rows.append({**campaign, "活动编号": "222", "币种": "CAD", "店铺": "模拟乙"})
        shop_reports.save(rev, "campaign_7d", rows, period=PERIOD)
    if fault == "revoked":
        member.configure(shop_reports.LX, enabled=False, node=member.BUILTIN, cap=None,
                         approved=True, actor="admin")
    elif fault == "stale":
        stamp = shop_reports.snapshot(rev, "campaign_7d")["fetched"]
        monkeypatch.setattr(shop_reports, "time", SimpleNamespace(time=lambda: stamp + 2 * policy.DAY))
    reply, run = await inspect_report("lingxing_dashboard")
    if fault == "revoked":
        assert not reply["ok"] and reply["status_code"] == 403 and "result" not in reply
        assert "模拟甲" not in str(reply)
    elif fault == "mixed":
        assert reply["result"]["mixed_currency"] and reply["result"]["totals"]["spend"] is None
    elif fault == "unsettled":
        assert reply["result"]["metric_quality"] == "unverified_attribution"
        assert reply["result"]["totals"]["spend"] == 60 and reply["result"]["attribution_window"] is None
    elif fault == "good":
        assert reply["result"]["attribution_window"] == 7
        assert len(prompts) == 1 and "模拟甲" in prompts[0]
        assert '"spend": 60' in prompts[0] and "USD" in prompts[0]
        assert not run["error"] and reply["result"]["totals"]["spend"] == 60
        jobs, _ = await operations.scan(operations.check({"rule": "ads"}))
        assert len(jobs) == 1 and "60.00 USD" in jobs[0].body
        return
    else:
        assert reply["result"]["quality"] == fault
    assert not prompts and run["error"] and not run["suggestions"]
    if fault != "mixed":  # 币种独立的单行规则可单独成立，不得拿混币合计作依据。
        with pytest.raises(operations.SourceError):
            await operations.scan(operations.check({"rule": "ads"}))


@pytest.mark.asyncio
async def test_inventory_missing_inbound_prevents_restock_inputs(rev, prompts):
    shop_reports.save(rev, "fba", [{"仓库": "测试仓", "MSKU": "SKU", "可售天数": 2, "FBA可售": 1}])
    reply, run = await inspect_report("store_inventory")
    result = reply["result"]
    assert result["quality"] == "partial" and result["rows"][0]["restock"] is None
    assert not prompts and run["error"] and not run["suggestions"]
    jobs, note = await operations.scan(operations.check({"rule": "inventory"}))
    assert not jobs and "跳过 1" in note



def test_report_body_is_still_forwarded_for_generated_documents():
    assert bot_prompts.program_result_text({"report": "市场调研正文", "id": "job"}) == "市场调研正文"
