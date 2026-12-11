"""用后端真实的选品引擎 + 测试样本（server/tests/fixtures/selection，已匿名）跑一份报告，
产出验证台 mock：client/harness/selection-sample.json。字段形状和后端完全一致，不手写。

后端改了选品结果的字段后重新生成：

    cd server && python ../client/harness/gen_selection_sample.py ../client/harness/selection-sample.json
"""
import asyncio, json, sys, tempfile
from contextlib import asynccontextmanager
from pathlib import Path
SERVER = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(SERVER / "tests"))
from app.core.config import settings
from app.services.selection import engine, fx, sop, sources, parse
from app.services import cross_source, ai_synthesis_service as ai
import test_selection as T

out = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
settings.data_dir = tmp
cross_source.configured = lambda surface="market": []
async def rate(cur): return {"rate": 7.1234, "currency": cur, "updated": "Tue, 02 Dec 2026", "stale": False}
fx.cny_per = rate
AI = """**一句话结论**：需求稳、头部不垄断，但毛利只在及格线附近，适合做差异化改良款，不适合打价格战。

**差异化方向**
- 质量是负面提及第一位（74 条），集中在边缘卷翘、清洗后残留，从材质厚度和包边做文章。
- 尺寸问题排第二，补齐半盘 / 1/4 盘规格。

**定价与卖点**：主攻价格带中位价附近，卖点写「不卷边」「可进洗碗机」。

**风险与核实**：近 5 年相关专利 1 件，立项前比对外观；退货率 2.85% 低于红线。

**下一步行动**
1. 向 3 家 1688 供应商要加厚样品。
2. 按改良款重算采购价后再评估一次。"""
async def brain(prompt, agent_retrieval=True): return "deepseek", AI
ai.run_text_chain = brain
@asynccontextmanager
async def fake_open(source, picked=()): yield T.FakeSession()
sources.open_session = fake_open
sources.primary = lambda: "sorftime"

async def go():
    meta = engine.create(node_id="3736921", name="Baking Mats", keyword="silicone baking mat", site="US",
                         profile=sop.merge_profile({}), candidate=None)
    await engine._tasks[meta["id"]]
    return meta["id"]
jid = asyncio.run(go())
job = engine.get(jid)
assert job["status"] == "done", job
# 图片地址置空（验证台离线，也不外链真实商品图）
for p in job["result"]["competitors"]:
    p["image"] = ""
cands = [{**c, **sop.candidate_score(c, sop.DEFAULT_PROFILE)} for c in parse.candidates(T._fx("candidates_name"))]
cands += [{**c, **sop.candidate_score(c, sop.DEFAULT_PROFILE)} for c in parse.candidates(T._fx("candidates_broad"))]
cands.sort(key=lambda c: (c.get("score") is None, -(c.get("score") or 0)))
# 「整个类目洞察」（附加项解锁）：用真实的解析 + 排版函数，喂测试里照实调抄的形状（数字是编的）
import test_selection_mcp_sources as TX
from app.services.selection import category_insight, source_xiyou
insight = category_insight.view(source_xiyou.insight_from(
    TX.XY_ASIN_COMP, TX.XY_BRAND_COMP, TX.XY_NEWREL, TX.XY_REVIEW, TX.XY_SEASON, TX.TODAY))
out.write_text(json.dumps({"job": job, "candidates": cands, "category_insight": insight}, ensure_ascii=False), encoding="utf-8")
print(jid, job["result"]["score"]["verdict"], job["result"]["score"]["total"], len(cands), "candidates")
print("ai:", job["result"]["ai"]["provider"], "profit ok:", job["result"]["profit"]["ok"], job["result"]["profit"]["margin"])
