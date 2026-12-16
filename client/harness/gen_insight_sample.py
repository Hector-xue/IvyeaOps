"""用后端真实的统一报告引擎（server/app/services/insight）+ 录制的 Sorftime 返回
（server/tests/fixtures/insight：关键词 yoga mat、ASIN B07H9PZGSP、US 站，评论已去名）跑出全部报告，
产出验证台 mock：client/harness/insight-sample.json。字段形状和后端完全一致，不手写。

AI 解读换成和真实长度相当的固定文字（验证台不调模型）；其余每个数都是引擎算出来的。

后端改了报告结构后重新生成：

    cd server && python ../client/harness/gen_insight_sample.py ../client/harness/insight-sample.json
"""
import asyncio
import json
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(SERVER / "tests"))

from app.services.insight import ai, fetch, jobs, metrics as M  # noqa: E402
import test_insight as T  # noqa: E402  (FakeSession / fake_structured / TODAY；导入时已 kinds.load())

out = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())

AI_TEXT = """## 一句话结论
需求大且稳，但首页被老品牌占住、评论门槛高，新品正面硬刚很难；更适合从细分场景（加厚护膝、旅行折叠）切进去，先用长尾词拿到自然位。

## 依据
- 月搜索量和近 3 个月同比都在「充足 / 平稳」档，蛋糕不缺。
- 首页前 3 名销量占比高、亚马逊自营也在首页，正面竞争的广告成本会很高。
- 长尾词里「加厚」「防滑」「旅行」三类搜索量不小、自然位前几名评论数明显更少，是能挤进去的位置。

## 建议
1. 主词先不投或只低价跑自动，预算放在 3~5 个长尾精准词上。
2. 主图和标题突出「加厚」和「不打滑」，这两点在差评里被反复提到。
3. 上架后 30 天看长尾词自然位，进了前两页再逐步加主词出价。

## 风险
旺季前后 CPC 会抬，按报告里的盈亏平衡 ACoS 设好出价上限，超了就停。"""


async def interpret(task, structure, facts, *, limit=900, agent=""):
    return {"text": AI_TEXT, "provider": "deepseek", "error": None}


REWRITE = {
    "title": "Gaiam Essentials Extra Thick Yoga Mat with Carrying Strap, Non Slip Exercise Mat for Pilates, Fitness & Workout, 72\" x 24\" x 2/5\" (10mm), Navy",
    "bullets": [
        "EXTRA THICK 10MM CUSHIONING: 2/5 inch high-density foam protects knees, hips and elbows on hard floors, so floor work, stretching and pilates stay comfortable.",
        "NON SLIP ON BOTH SIDES: textured top keeps hands and feet in place during flows; the bottom grips wood, tile and carpet so the mat stays put.",
        "FULL SIZE 72 X 24 INCHES: long and wide enough for most heights, with room to move through lunges, planks and floor stretches without stepping off.",
        "EASY TO CARRY AND STORE: rolls up tight and fastens with the included Easy-Cinch strap; light enough for the gym, the studio or the living room.",
        "SIMPLE TO CLEAN: wipe with mild soap and water and let it air dry; free of 6P phthalates for a mat you can use every day.",
    ],
    "notes": "保留原标题里的品牌、厚度和尺寸；补回 fitness 和 pilates 两个高搜索量词；五点按「缓冲 → 防滑 → 尺寸 → 收纳 → 清洁」排，每条先写结论再写细节。",
}


async def structured(task, schema, payload, **kw):
    if "reviews" in payload:
        return await T.fake_structured(task, schema, payload)
    return {"data": REWRITE, "provider": "deepseek", "error": None}


@asynccontextmanager
async def _open(cls=None, on_spent=None):
    s = T.FakeSession()
    # 让「已扣点数」和真跑一样累加（假会话自己不回调）
    orig = s.call

    async def call(tool, args):
        data, err = await orig(tool, args)
        if on_spent and err is None:
            on_spent(fetch.COST.get(tool, 0))
        return data, err
    s.call = call
    yield s


async def _fx(cur):
    return {"rate": 7.1234, "currency": cur, "updated": "2026-12-02", "stale": False}

fetch.Session.open = classmethod(lambda cls, on_spent=None: _open(on_spent=on_spent))
fetch.configured = lambda: True
ai.interpret = interpret
ai.structured = structured
M.beijing_today = lambda: T.TODAY
jobs.root_dir = lambda: T._mk(tmp / "insight")
from app.services.selection import fx  # noqa: E402
fx.cny_per = _fx
from app.services.insight import keywords as _kw  # noqa: E402
_kw.extra_sources = lambda requested, host="": []   # 不碰本机配置的卖家精灵 / 自定义源（会真的发请求）

RUNS = [
    ("market_keyword", {"keyword": "yoga mat", "site": "US"}),
    ("market_asin", {"asin": "B07H9PZGSP", "site": "US"}),
    ("playbook", {"mode": "keyword", "query": "yoga mat", "site": "US", "price": 29.99, "cost": 6.5}),
    ("playbook", {"mode": "asin", "query": "B07H9PZGSP", "site": "US"}),
    # 站点没有转化率数据（日本站实跑的样子）：结论、出价表、预算都按 10% 假设，并处处标「假设」
    ("playbook", {"mode": "keyword", "query": "yoga mat", "site": "US", "price": 60, "cost": 5}, "no_conversion"),
    ("deep_keyword", {"keyword": "yoga mat", "site": "US", "asin": "B07H9PZGSP"}),
    ("deep_competitor", {"asin": "B07H9PZGSP", "site": "US"}),
    ("deep_traffic", {"asin": "B07H9PZGSP", "site": "US"}),
    ("deep_reviews", {"asin": "B07H9PZGSP", "site": "US"}),
    # 多个 ASIN 对比 / 类目痛点：录制数据不分 ASIN，三个 ASIN 拿到的是同一批评论（形状和真实一致，数字只作样子）
    ("deep_reviews", {"mode": "multi", "asins": ["B07H9PZGSP", "B0CXYZ1234", "B0DXYZ5678"], "site": "US"}),
    ("deep_reviews", {"mode": "category", "query": "yoga mat", "top": 5, "site": "US"}),
    ("deep_listing", {"asins": ["B07H9PZGSP"], "site": "US", "fields": ["title", "bullets"], "style": "professional"}),
    ("keyword_strategy", {"mode": "asin", "query": "B07H9PZGSP", "site": "US"}),
    ("keyword_strategy", {"mode": "keyword", "query": "yoga mat", "site": "US", "price": 29.99, "target_acos": 25}),
]


async def main():
    done = []
    for key, params, *flags in RUNS:
        saved = (M.click_conversion, M.extend_rows)
        if "no_conversion" in flags:
            real_extend = M.extend_rows
            M.click_conversion = lambda *a, **k: None
            M.extend_rows = lambda ext: [dict(r, click_conversion=None) for r in real_extend(ext)]
        meta = jobs.create(key, params)
        full = await jobs.wait(meta["id"])
        M.click_conversion, M.extend_rows = saved
        assert full and full["status"] == "done", (key, full and full.get("error"))
        done.append(full)
        await asyncio.sleep(0.01)   # created_at 精度到秒也能分出先后（列表按它排序）
    return done

got = asyncio.run(main())
out.write_text(json.dumps({"jobs": got}, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(out, len(got), "jobs,", out.stat().st_size // 1024, "KB")
for j in got:
    print(" ", j["kind"], j["status"], j["spent"], "点", (j.get("verdict") or {}).get("label"))
