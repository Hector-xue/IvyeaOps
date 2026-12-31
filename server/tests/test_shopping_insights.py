"""购物监测的 AI 边界；用合成文本核对，测试绝不接外部接口。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.core.errors import ServiceError
from app.services import shopping_insights as insights


TASK = {"name": "Example", "brand": "Example", "site": "US", "asin": "B000TEST01",
        "competitors": ["B000TEST02"], "facts": "Batteries sold separately."}


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture()
def generate(monkeypatch):
    async def structured(instruction, schema, payload):
        assert "禁止调用工具" in instruction
        assert "secret" not in json.dumps(payload)
        return {"data": data}

    data = {}
    monkeypatch.setattr(insights.ai, "structured", structured)
    monkeypatch.setattr(insights, "_listing", lambda *args: "")
    monkeypatch.setattr(insights, "_market", lambda *args: "")
    monkeypatch.setattr(insights.warehouse, "for_source", lambda source: None)
    return data


def test_warehouse_scope_no_live_fetch(generate, monkeypatch):
    def lookup(tool, args):
        assert args.get("site", args.get("amz_site", args.get("keyword_support_site"))) == "US"
        data = {
            "product_detail": {"asin": args["asin"], "title": args["asin"] + " title"},
            "product_content": {"asin": "B000OTHER9", "description": "wrong item"},
            "product_reviews": [{"content": "difficult at night", "user": "secret"}],
            "product_traffic_terms": [{"keyword": "wildlife"}],
            "product_customers_say": {"details": [{"keyword": "easy", "mention": 4}]},
        }.get(tool)
        return SimpleNamespace(data={"doc": {}, "data": data})
    monkeypatch.setattr(insights.warehouse, "for_source", lambda source: SimpleNamespace(lookup=lookup))
    context = insights._context({**TASK, "api_key": "secret"})
    assert "wrong item" not in str(context)
    assert "secret" not in str(context)
    assert context["核对资料"]["数据仓商品页"] == "B000TEST01 title"
    assert context["需求线索"]["竞品标题"] == {"B000TEST02": "B000TEST02 title"}
    assert context["需求线索"]["买家反馈"][0]["theme"] == "easy"
    assert context["需求线索"]["关键词"] == ["wildlife"]


def test_listing_matches_site_asin_not_merchant_draft(monkeypatch):
    from app.services.listing import projects
    monkeypatch.setattr(projects, "list_projects", lambda: [
        {"id": a, "marketplace": b, "asin": c} for a, b, c in (
            ("a", "JP", TASK["asin"]), ("b", "US", "B000TEST02"), ("c", "US", TASK["asin"]))])

    def project_row(pid, columns):
        assert pid == "c"
        return {"marketplace": "US", "asin": TASK["asin"], "scrape_data": json.dumps({
            "title": "Original", "bullets": ["First point"], "manual": {"description": "Different item"}})}
    monkeypatch.setattr(projects, "project_row", project_row)
    assert insights._listing(TASK["asin"], "US") == "Original First point"


def test_questions_cannot_contaminate_natural_or_duplicate(generate):
    generate["questions"] = [
        {"prompt": "How about Example?", "kind": "feature", "mode": "natural"},
        {"prompt": "How about example?", "kind": "feature", "mode": "control"},
        {"prompt": "Any wildlife camera?", "kind": "category", "mode": "natural"},
        {"prompt": "What is included?", "kind": "accuracy", "mode": "asin"},
        {"prompt": "What is in B000TEST01?", "kind": "accuracy", "mode": "natural"},
    ]
    rows = run(insights.questions({**TASK, "raw": "secret"}))
    assert [r["mode"] for r in rows] == ["control", "natural", "asin"]


def _sample(mode, **kwargs):
    return {**{"id": "row-" + mode, "ok": True, "created": 1, "prompt": "Budget camera?", "mode": mode, "cards": [],
                   "position": None, "mention": False, "content": "Includes batteries.", "raw": "secret"}, **kwargs}


def test_separate_modes_exact_evidence_and_no_invented_links(generate):
    samples = [_sample("asin", position=1), _sample("natural", mention=True),
               _sample("control", position=2), _sample("natural", ok=False, position=1)]
    generate["items"] = [
        {"ref": 1, "area": "认知", "status": "疑似错误", "quote": "Includes batteries", "basis": "sold separately",
             "text": "核实电池是否包含"},
        {"ref": 1, "area": "认知", "status": "一致", "quote": "Includes batteries", "basis": "not found", "text": "待复核"},
        {"ref": 2, "area": "图片文案", "quote": "Budget camera", "text": "看包装图 [#fake]"},
        {"ref": 88, "area": "标题", "quote": "Includes batteries", "text": "无效引用"},
        {"ref": 2, "area": "认知", "quote": "Includes batteries", "text": "错误分组"},
        {"ref": 3, "area": "关键词", "quote": "fake quote", "text": "虚假引文"},
    ]
    report = run(insights.analyze(TASK, {}, samples))
    assert "自然购物 1 次，商品卡命中 0/1，首位 0/1，正文品牌提及 1/1" in report
    assert "对照测试 1 次，商品卡命中 1/1，首位 0/1" in report
    assert "疑似错误" in report and "[#row-asin]" in report and "待核实" in report
    assert "[#row-natural]" in report and "[#fake]" not in report
    assert all(t not in report for t in ("无效引用", "虚假引文", "错误分组", "**一致**"))
    assert "已过滤 3 条" in report


def test_real_position_of_target_after_top_cards_and_false_absence(generate):
    rows = insights._evidence([_sample(
        "asin", position=6, content="Includes batteries. " * 500,
        cards=[{"position": i, "asin": f"B000TEST0{i}"} for i in range(1, 7)])])
    assert [r["position"] for r in rows[0]["cards"]] == [1, 2, 3, 4, 6]
    data = {"items": [{"ref": 1, "area": "认知", "status": "缺失", "quote": "Includes batteries",
                           "basis": "sold separately", "text": "核对包装"}]}
    assert "待核实" in str(insights._notes(data, rows, insights._context(TASK)))


def test_no_samples_or_valid_agent_output_fails_closed(generate):
    for operation, status in ((insights.analyze(TASK, {}, []), 422), (insights.questions(TASK), 502),
                              (insights.analyze(TASK, {}, [_sample("natural")]), 502)):
        with pytest.raises(ServiceError) as exc:
            run(operation)
        assert exc.value.status_code == status



def test_japan_questions_skip_unsupported_context_and_long_prompts(generate):
    generate["questions"] = [
        {"prompt": "What is in B000TEST01?", "kind": "accuracy", "mode": "asin"},
        {"prompt": "x" * 501, "kind": "budget", "mode": "natural"},
        {"prompt": "どれがおすすめですか？", "kind": "category", "mode": "natural"},
    ]
    assert run(insights.questions({**TASK, "site": "JP"})) == [generate["questions"][-1]]


def test_reject_unseen_prices_and_invented_rivals(generate):
    sample = insights._evidence([_sample("natural", cards=[{"position": 1, "asin": "B000TEST02", "price": "$50"}])])[0]
    context = insights._context(TASK)
    assert insights._supported("对照 B000TEST02 的 $50 定价", sample, context)
    assert not insights._supported("推荐率达到 50%", sample, context)
    assert not insights._supported("竞品仅需 $12.99", sample, context)
    assert not insights._supported("高频竞品 B000ZZZZ02", sample, context)


def test_long_diagnosis_keeps_each_verified_listing_area(generate):
    # A detailed hardware audit can fill the first 25 slots before the proposed edits.
    items = [{"ref": 1, "area": "认知", "quote": "Includes batteries", "text": f"核对附件{chr(65+i)}"}
             for i in range(26)]
    items += [{"ref": 2, "area": "标题", "quote": "missing quote", "text": "无出处"}]
    items += [{"ref": 2, "area": area, "quote": "Budget camera", "text": f"改进{area}"}
              for area in insights._AREAS]
    generate["items"] = items
    report = run(insights.analyze(TASK, {}, [_sample("asin"), _sample("natural")]))
    assert all(f"**{area}** 改进{area}" in report for area in insights._AREAS)
    assert report.count("[#row-natural]") == 7
    assert "无出处" not in report
    assert report.count("[#row-asin]") <= 14
    assert "合并" in report or "精简" in report


def test_unverified_area_is_flagged_without_inventing_copy(generate):
    generate["items"] = [{"ref": 1, "area": "标题", "text": "补入真实用途", "quote": "Budget camera"},
                         {"ref": 1, "area": "关键词", "text": "无依据内容", "quote": "not real"}]
    report = run(insights.analyze(TASK, {}, [_sample("natural")]))
    assert "无依据内容" not in report and "**关键词**" not in report
    assert "缺少可核验改稿" in report and "关键词" in report
