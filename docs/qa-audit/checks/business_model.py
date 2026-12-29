"""Hosted QA only. Self-contained synthetic ledger, local model and real Ops bridge."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

import httpx
import uvicorn


def seed(wh):
    wh.save_stores([{"sid": n, "name": f"Fixture{n}", "country": "US"} for n in (41, 52)])
    # A dropped by 80/day. B grew by 40/day but profit fell. 52 is out of scope.
    for day in range(1, 15):
        recent = day >= 8
        rows = []
        for name, sales, units, cost, ad_sales, gross, settled, refunds, returns, stock in [
            ("B00000001A", 120 if recent else 200, 6 if recent else 10, 12, 48, 20, 12, 0, 0, 4),
            ("B00000002B", 120 if recent else 80, 6 if recent else 4, 24, 72,
             4 if recent else 16, 0 if recent else 8, 2 if recent else 0, 1, 220),
        ]:
            row = dict.fromkeys(wh.SUM_METRICS, 0)
            row.update(asin=name, parent_asin="B00000000P", amount=sales, net_amount=sales,
                       volume=units, order_items=units-1, spend=cost, ads_sp_cost=cost,
                       ad_sales_amount=ad_sales, ad_order_quantity=2, clicks=20, impressions=400,
                       sessions_total=50, page_views_total=70, buy_box_percentage=.95,
                       predict_gross_profit=gross, gross_profit=settled, return_count=refunds,
                       return_goods_count=returns, afn_fulfillable_quantity=stock)
            rows.append(row)
        date = f"2026-11-{day:02}"
        wh.replace_day(41, date, "USD", rows)
        wh.replace_day(52, date, "USD", [dict(rows[0], amount=9999)])
        if recent:
            wh.replace_day(41, date, "USD", rows)  # replay must be idempotent


CASES = [
    "对比这7天和前7天的销售额和销量，找出销售额下降的主要商品。给出两期金额、销量及证据，说明能否断定是广告造成的。",
    "分析 B00000002B 的广告效率与退款异常。列花费、广告销售额、ACOS、TACOS、ROAS、退款率和退货率。能据此直接否定搜索词吗？",
    "哪些产品销量增长但订单毛利下降？对照上期和本期给出产品销量与订单毛利。再评估断货风险，有无足够依据确定补货数量？",
]


async def exercise(root, password):
    from app.main import app
    from app.services import ivyea_ops_tools as tools
    from app.core import security, hub_settings
    from app.core.config import settings
    from app.services.bi import warehouse as wh, query
    from ivyea_agent import agent_loop, ops_bridge, agent_tools
    from ivyea_agent.providers.openai_compat import OpenAICompatProvider

    assert settings.data_dir == root / "data"
    origin = "http://127.0.0.1:18833"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18833, log_config=None,
                                          access_log=False, timeout_graceful_shutdown=3))
    running = asyncio.create_task(server.serve())
    try:
        while not server.started and not running.done():
            await asyncio.sleep(.1)
        assert server.started
        async with httpx.AsyncClient(base_url=origin, headers={"Origin": origin}, trust_env=False) as c:
            res = await c.post("/api/auth/login", json={"username": "admin", "password": password})
            assert res.is_success, res.status_code
            cookie = c.cookies.get(settings.session_cookie_name)
            user = security.require_user_info(cookie)
            ck = security.current_session.set(security.session_digest(cookie))
        hub_settings.save({"bi_currency": "USD"})
        seed(wh)
        data = query.overview("2026-11-08", "2026-11-14", [41])
        assert data["quality"] == "complete" and data["totals"]["amount"] == 1680
        assert data["prev"]["totals"]["amount"] == 1960 and data["totals"]["volume"] == 84
        assert data["prev"]["totals"]["volume"] == 98
        # The Agent itself can require task progress before it permits any Ops call.
        # Offer its real bookkeeping tools too. Do not disable the gate or pre-fill a plan.
        names = {"ivyea_ops_list_tools", "ivyea_ops_call_tool", "ivyea_ops_read_result",
                 "todo_write", "progress_update"}
        selected = [t for t in agent_loop.TOOL_SCHEMAS if t["function"]["name"] in names]
        assert {t["function"]["name"] for t in selected} == names
        cases = [int(i) for i in os.environ.get("QA_MODEL_CASES", "0,1,2").split(",")]
        assert cases and all(0 <= i < len(CASES) for i in cases)

        class Model(OpenAICompatProvider):
            def chat(self, messages, tools=None, **kwargs):
                msg = super().chat(messages, tools=tools, temperature=0, timeout=360)
                print("MODEL CHOICES", json.dumps(msg["tool_calls"], ensure_ascii=False)[:1500], flush=True)
                return msg

        # Only local analysis is within this experiment's authority. Keep discovery unmodified.
        original = ops_bridge.call

        def restricted(ctx, name, arguments):
            if name not in {"bi_query", "bi_margin_diagnosis", "bi.overview", "bi.table",
                            "store_profit", "store_inventory", "lingxing_dashboard"}:
                return "实验只允许读取隔离样本，其他操作已拦截。"
            result = original(ctx, name, arguments)
            print("TOOL FEEDBACK", name, len(result), json.dumps(result[:1800], ensure_ascii=False), flush=True)
            return result

        ops_bridge.call = restricted
        try:
            for i in cases:
                question = CASES[i]
                token = tools.issue_bridge_token("none", principal=user)
                ctx = agent_tools.ToolContext(ops_bridge={"version": 2, "base_url": origin + "/api/ivyea-agent-bridge",
                                                         "token": token}, ops_readonly=True, session_id=f"blind{i}")
                messages = [{"role": "system", "content": "你是亚马逊运营分析员。通过工作台只读工具核对数据，严禁编造和写入，缺数据要指出。用中文简答并标明来源、期间、单位。"},
                            {"role": "user", "content": "请查本机数据仓，领星 API 来源，店铺编号 41，2026-11-08 至 2026-11-14。" + question}]
                print("QUESTION", i, question, flush=True)
                try:
                    model = Model("", "qa", "http://127.0.0.1:18834/v1")
                    answer = await asyncio.to_thread(agent_loop.run_turn, model, ctx, messages, max_steps=8,
                                                     tools=selected, narrate=lambda _: None)
                    print("ANSWER", i, json.dumps(answer, ensure_ascii=False), flush=True)
                    print("PROGRESS", i, ctx.progress_required, ctx.progress_started,
                          json.dumps(ctx.progress_final, ensure_ascii=False)[:1200], flush=True)
                finally:
                    assert (await asyncio.to_thread(ops_bridge.request, ctx, "/release", {})).get("ok")
                    assert not (await asyncio.to_thread(ops_bridge.request, ctx, "/prepare",
                                                        {"name": "bi_query", "arguments": {}})).get("ok")
                    print("RELEASE VERIFIED", i, flush=True)
        finally:
            ops_bridge.call = original
            security.current_session.reset(ck)
    finally:
        server.should_exit = True
        await running


if __name__ == "__main__":
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Only run in an isolated GitHub-hosted job")
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "server"))
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder:
        os.chdir(folder)
        os.environ.update(IVYEA_HOME=folder + "/agent", IVYEA_OPS_DATA_DIR=folder + "/data",
                          ADMIN_PASSWORD=secrets.token_hex(20), IVYEA_OPS_SECRET=secrets.token_hex(32),
                          IVYEA_OPS_COOKIE_NAME="blind_qa", IVYEA_OPS_COOKIE_SECURE="false",
                          IVYEA_OPS_ALLOWED_ORIGINS="http://127.0.0.1:18833", IVYEA_OPS_LOG_FILE="0")
        asyncio.run(exercise(Path(folder), os.environ["ADMIN_PASSWORD"]))
