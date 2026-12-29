"""选品深度评估的后台任务：按 SOP 逐步取数 → 程序计算 → 评分 → AI 写解读 → 落盘。

- 每个任务一个目录：``<用户数据目录>/selection/<job_id>/``，里面 meta.json（状态、逐步进度）、
  result.json（全部结构化结果）、report.md。进程重启后从盘上读，进度不丢。
- 同时最多跑 2 个（Sorftime 一个评估要并发调十几次接口，再多容易超时）。
- 取消：直接取消协程，已经发出去的那一次调用会白扣点，之后的不再发。
- 一步失败不拖垮整份报告：那一步标「出错 / 没取到」，后面照跑；只有「市场」和「竞品」都没取到才判失败。
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.services.selection import category_insight, fx, sop, sources

logger = logging.getLogger("ivyea.services.selection.engine")

MAX_CONCURRENT = 2
HISTORY_MAX = 60
AI_TIMEOUT_S = 300.0

#: (key, 标题[, 要哪项能力])。带能力的步骤只在这次有这项能力时出现（例：勾了附加项才有的「类目洞察」），
#: 免得每份报告都挂一行「跳过」。
STEPS: List[tuple] = [
    ("market", "市场体检"),
    ("competition", "竞争格局"),
    ("insight", "整个类目洞察", "category_insight"),
    ("keywords", "需求与流量"),
    ("voc", "差异化机会"),
    ("profit", "利润测算"),
    ("risk", "风险排查"),
    ("cross", "交叉验证"),
    ("score", "评分结论"),
    ("ai", "AI 解读"),
]

_tasks: Dict[str, asyncio.Task] = {}
_sem: Optional[asyncio.Semaphore] = None


def _known_share(products, field):
    known = [row[field] for row in products if row.get(field) is not None]
    return round(sum(map(bool, known)) * 100 / len(known), 1) if known else None


def _semaphore() -> asyncio.Semaphore:
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(MAX_CONCURRENT)
    return _sem


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def root_dir() -> Path:
    """当前请求用户的选品目录（管理员 / 后台 = 共享数据目录）。"""
    from app.core.security import user_data_dir
    path = Path(user_data_dir()) / "selection"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _valid_id(job_id: str) -> bool:
    return bool(job_id) and len(job_id) <= 40 and all(c.isalnum() for c in job_id)


# ── 对外接口 ─────────────────────────────────────────────────────────────────

def steps_for(caps: Any) -> List[Dict[str, Any]]:
    """这次任务的步骤：要某项能力的步骤只在有这项能力时出现。"""
    have = set(caps or ())
    return [{"key": st[0], "title": st[1], "status": "pending", "note": ""} for st in STEPS
            if len(st) < 3 or st[2] in have]


def create(*, node_id: str, name: str, keyword: str, site: str, profile: Dict[str, Any],
           candidate: Optional[Dict[str, Any]] = None, source: Optional[str] = None,
           agent: str = "", cross: bool = True) -> Dict[str, Any]:
    """建任务并立刻在后台开跑。数据源没配抛 RuntimeError。

    cross：要不要拿其余已接的数据源交叉验证（页面选「全部已接的」= 要，选了某一家 = 只用那一家）。"""
    source = source or sources.primary()
    if not source:
        raise RuntimeError("选品需要一家有类目数据的数据源：Sorftime（系统配置 → 市场数据 填 Key），"
                           "或在「系统配置 → 数据源」接入 Helium 10 / 西柚")
    caps = sources.capabilities_for(source, profile.get("options"))
    base = root_dir()
    job_id = uuid.uuid4().hex[:12]
    meta = {
        "id": job_id, "status": "queued", "created_at": _now(), "started_at": None, "finished_at": None,
        "error": None, "source": source, "source_label": sources.LABELS.get(source, source), "cross": bool(cross),
        "title": name or node_id,
        "input": {"node_id": node_id, "name": name, "keyword": keyword, "site": site,
                  "currency": fx.currency_of(site), "profile": profile, "candidate": candidate,
                  "agent": agent},
        "steps": steps_for(caps),
        "spent": 0, "estimate": sources.estimate_cost(profile, source), "unit": sources.REGISTRY[source].unit, "verdict": None, "total": None,
    }
    jd = base / job_id
    _write_json(jd / "meta.json", meta)
    _prune(base)
    task = asyncio.create_task(_run(jd, meta))
    _tasks[job_id] = task
    task.add_done_callback(lambda _t, jid=job_id: _tasks.pop(jid, None))
    return meta


def list_jobs(limit: int = HISTORY_MAX) -> List[Dict[str, Any]]:
    base = root_dir()
    out = []
    for entry in base.iterdir():
        if entry.is_dir():
            meta = _read_json(entry / "meta.json")
            if meta:
                out.append(meta)
    out.sort(key=lambda m: m.get("created_at") or "", reverse=True)
    return out[:limit]


def get(job_id: str) -> Optional[Dict[str, Any]]:
    if not _valid_id(job_id):
        return None
    jd = root_dir() / job_id
    meta = _read_json(jd / "meta.json")
    if not meta:
        return None
    result = _read_json(jd / "result.json")
    report = ""
    try:
        report = (jd / "report.md").read_text(encoding="utf-8")
    except OSError:
        pass
    return {**meta, "result": result, "report_md": report}


def cancel(job_id: str) -> bool:
    task = _tasks.get(job_id)
    if task and not task.done():
        task.cancel()
        return True
    return False


def delete(job_id: str) -> bool:
    if not _valid_id(job_id):
        return False
    cancel(job_id)
    jd = root_dir() / job_id
    if not jd.is_dir():
        return False
    shutil.rmtree(jd, ignore_errors=True)
    return True


def job_dir(job_id: str) -> Optional[Path]:
    if not _valid_id(job_id):
        return None
    jd = root_dir() / job_id
    return jd if (jd / "meta.json").is_file() else None


def _prune(base: Path) -> None:
    """只留最近 HISTORY_MAX 条；在跑的不删。"""
    metas = []
    for entry in base.iterdir():
        meta = _read_json(entry / "meta.json") if entry.is_dir() else None
        if meta:
            metas.append((meta.get("created_at") or "", entry, meta.get("status")))
    metas.sort(reverse=True)
    for _, entry, status in metas[HISTORY_MAX:]:
        if status not in ("queued", "running"):
            shutil.rmtree(entry, ignore_errors=True)


def sweep_interrupted() -> int:
    """启动时调用：上次进程里没跑完的任务一律标失败（协程已经不在了，永远不会再动）。"""
    from app.core.config import settings
    data_dir = Path(settings.data_dir)
    roots = [data_dir / "selection"]
    users = data_dir / "users"
    if users.is_dir():
        roots += [p / "selection" for p in users.iterdir() if p.is_dir()]
    count = 0
    for base in roots:
        if not base.is_dir():
            continue
        for entry in base.iterdir():
            meta = _read_json(entry / "meta.json") if entry.is_dir() else None
            if meta and meta.get("status") in ("queued", "running"):
                meta.update(status="failed", error="服务重启，任务中断了，重新发起即可", finished_at=_now())
                for step in meta.get("steps") or []:
                    if step.get("status") in ("pending", "running"):
                        step["status"] = "skipped"
                _write_json(entry / "meta.json", meta)
                count += 1
    return count


# ── 跑任务 ───────────────────────────────────────────────────────────────────

class _Ctx:
    def __init__(self, jd: Path, meta: Dict[str, Any]) -> None:
        self.jd, self.meta = jd, meta

    def step(self, key: str, status: str, note: str = "") -> None:
        for s in self.meta["steps"]:
            if s["key"] == key:
                s["status"], s["note"] = status, note[:300]
        _write_json(self.jd / "meta.json", self.meta)


async def _run(jd: Path, meta: Dict[str, Any]) -> None:
    ctx = _Ctx(jd, meta)
    try:
        async with _semaphore():
            meta.update(status="running", started_at=_now())
            _write_json(jd / "meta.json", meta)
            result = await _evaluate(ctx)
            from app.services.selection import export
            _write_json(jd / "result.json", result)
            (jd / "report.md").write_text(export.to_markdown(result), encoding="utf-8")
            score = result.get("score") or {}
            meta.update(status="done", finished_at=_now(), verdict=score.get("verdict"), total=score.get("total"))
            _write_json(jd / "meta.json", meta)
    except asyncio.CancelledError:
        meta.update(status="cancelled", finished_at=_now(), error="已取消")
        for s in meta["steps"]:
            if s["status"] in ("pending", "running"):
                s["status"] = "skipped"
        _write_json(jd / "meta.json", meta)
        raise
    except Exception as exc:  # noqa: BLE001 — 任务边界：任何异常都要落成「失败 + 原因」，不能让任务卡在 running
        logger.exception("选品评估失败 %s", meta.get("id"))
        meta.update(status="failed", finished_at=_now(), error=str(exc)[:500] or type(exc).__name__)
        for s in meta["steps"]:
            if s["status"] in ("pending", "running"):
                s["status"] = "skipped"
        _write_json(jd / "meta.json", meta)


def _status(ok_parts: int, total_parts: int) -> str:
    if ok_parts <= 0:
        return "nodata"
    return "ok" if ok_parts >= total_parts else "partial"


def _recent_patents(items: List[Dict[str, Any]], years: int = 5) -> int:
    cutoff = datetime.now().year - years
    count = 0
    for p in items:
        date = p.get("publication_date") or p.get("application_date") or ""
        if len(date) >= 4 and date[:4].isdigit() and int(date[:4]) >= cutoff:
            count += 1
    return count


async def _cross_step(ctx: Any, meta: Dict[str, Any], result: Dict[str, Any], main_kw: str, site: str) -> None:
    """⑦ 交叉验证：已接的每家按统一口径取一遍主关键词的核心指标，程序比对（主数据源那家排第一）。"""
    ctx.step("cross", "running")
    try:
        from app.services import cross_source
        ids = cross_source.all_ids("keyword", first_label=meta["source_label"])
        if len(ids) >= 2 and main_kw:
            snaps = await cross_source.collect(ids, "keyword", main_kw, site)
            result["cross"] = cross_source.compare(snaps, "keyword")
            ok = result["cross"]["ok_sources"]
            ctx.step("cross", "ok" if ok >= 2 else "partial", f"{ok}/{len(ids)} 家取到数据")
        else:
            ctx.step("cross", "skipped", "只配了一个能比对的数据源")
    except Exception as exc:  # noqa: BLE001 — 交叉验证是附加信息
        logger.warning("选品交叉验证失败", exc_info=True)
        ctx.step("cross", "error", str(exc)[:200])


async def _evaluate(ctx: _Ctx) -> Dict[str, Any]:
    meta = ctx.meta
    inp = meta["input"]
    node, site, profile = inp["node_id"], inp["site"], inp["profile"]
    warnings: List[str] = []
    result: Dict[str, Any] = {"version": 1, "input": inp, "source": meta["source"],
                              "source_label": meta["source_label"], "generated_at": None}
    caps = set(sources.capabilities_for(meta["source"], profile.get("options")))

    async with sources.open_session(meta["source"], profile.get("options")) as s:
        candidate = inp.get("candidate") or None
        if not candidate and inp.get("name"):
            candidate = await s.candidate_for(node, inp["name"], site)
        candidate = candidate or {}

        # ① 市场体检
        ctx.step("market", "running")
        market, errs = await s.market(node, site)
        report, ext, trend = market["report"], market["extended"], market["trend"]
        warnings += errs
        n_ok = sum(1 for x in (report, ext, trend) if x)
        ctx.step("market", _status(n_ok, 3), "；".join(errs)[:300])
        new6m = sop.new_listing_stats(ext, "new6m")
        new3m = sop.new_listing_stats(ext, "new3m")
        result["market"] = {
            "top100_units": report.get("top100_units") if report.get("top100_units") is not None
            else candidate.get("top100_units"),
            "top100_revenue": report.get("top100_revenue") if report.get("top100_revenue") is not None
            else candidate.get("top100_revenue"),
            "avg_price": report.get("avg_price") if report.get("avg_price") is not None else candidate.get("avg_price"),
            "return_rate": report.get("return_rate"),
            "product_total": report.get("product_total"),
            "avg_listing_days": report.get("avg_listing_days"),
            "pool": ext,                       # 长尾分层快照（Top100 + 月销>10 的长尾）
            "new6m": new6m, "new3m": new3m,
            "trend": [{"month": m, "units": v} for m, v in trend],
            "category_yoy": sop.yoy(trend),
            "forecast": report.get("forecast") or [],
        }

        # ② 竞争格局
        ctx.step("competition", "running")
        products, err = await s.competitors(node, site)
        if err:
            warnings.append(err)
        bands = sop.price_bands(products)
        band = sop.main_band(bands, profile)
        reviews = [p["reviews"] for p in products if p.get("reviews") is not None]
        avg_reviews = round(sum(reviews) / len(reviews)) if reviews else candidate.get("avg_reviews")
        if not products and not report:
            ctx.step("competition", "nodata", err or "")
            raise RuntimeError("这个类目的市场报告和竞品列表都没取到，没法评估：" + "；".join(warnings[:3]))
        ctx.step("competition", _status(int(bool(products)) + int(bool(report)), 2), err or "")
        result["competition"] = {
            "top3_product_share": report.get("top3_product_share") if report.get("top3_product_share") is not None
            else candidate.get("top3_product_share"),
            "top3_brand_share": report.get("top3_brand_share") if report.get("top3_brand_share") is not None
            else candidate.get("top3_brand_share"),
            "top3_seller_share": report.get("top3_seller_share") if report.get("top3_seller_share") is not None
            else candidate.get("top3_seller_share"),
            "amazon_share": report.get("amazon_share") if report.get("amazon_share") is not None
            else candidate.get("amazon_share"),
            "china_share": candidate.get("china_share"),
            "avg_reviews": avg_reviews,
            "low_review_share": sop.low_review_share(report.get("ratings_bands") or []),
            "brands": (report.get("brands") or [])[:10],
            "sellers": (report.get("sellers") or [])[:10],
            "ratings_bands": report.get("ratings_bands") or [],
            "top_n": report.get("top_n") or [],
            "price_bands": bands,
            "main_band": band,
            "a_plus_share": _known_share(products, "a_plus"),
            "video_share": _known_share(products, "video"),
        }
        result["competitors"] = products

        # ②½ 整个类目洞察（附加项解锁；口径和 Top100 不同，单独成一节、不进打分，见 category_insight.py）
        result["category_insight"] = None
        if "category_insight" in caps:
            ctx.step("insight", "running")
            data, errs = await s.category_insight(node, site)
            warnings += errs
            view = category_insight.view(data)
            result["category_insight"] = view if view["rows"] else None
            ctx.step("insight", "ok" if view["rows"] and not errs else ("partial" if view["rows"] else "error"),
                     "；".join(errs)[:300])

        # ③ 需求与流量
        ctx.step("keywords", "running")
        cat_kws, err1 = await s.category_keywords(node, site)
        main_kw = (inp.get("keyword") or "").strip()
        if not main_kw:
            core = [k for k in cat_kws if k.get("kind") == "核心词"] or cat_kws
            main_kw = core[0]["keyword"] if core else (inp.get("name") or "")
        detail, kw_trend, errs = (await s.keyword(main_kw, site)) if main_kw else ({}, [], ["没有可用的主关键词"])
        errs = [e for e in [err1, *errs] if e]
        warnings += errs
        ctx.step("keywords", _status(sum(1 for x in (cat_kws, detail, kw_trend) if x), 3), "；".join(errs)[:300])
        # 关键词趋势优先（年份长）；它断档或不够两年时退回类目趋势
        season = sop.seasonality(kw_trend)
        if season.get("ratio") is None:
            season = sop.seasonality(trend)
        avg_price = (band or {}).get("median_price") or result["market"]["avg_price"]
        result["keywords"] = {
            "main": main_kw, "detail": detail,
            "trend": [{"month": m, "volume": v} for m, v in kw_trend[-36:]],
            "keyword_yoy": sop.yoy(kw_trend),
            "season": season,
            "flow_value": sop.flow_value(detail.get("cpc"), avg_price),
            "long_tail_share": sop.long_tail_share(cat_kws),
            "category_keywords": [dict(kw) for kw in cat_kws[:20]],
        }

        # ④ 差异化机会
        ctx.step("voc", "running")
        top_n = int(profile.get("voc_top") or 0)
        if top_n <= 0 or "voc" not in caps:
            result["voc"] = {"pains": [], "drivers": [], "products_covered": 0, "summaries": []}
            ctx.step("voc", "skipped", "画像里关掉了买家声音" if top_n <= 0 else f"{meta['source_label']} 没有这项数据")
        else:
            ranked = sorted((p for p in products if p.get("units") is not None), key=lambda p: p["units"], reverse=True)
            asins = [p["asin"] for p in ranked[:top_n]]
            says, errs = await s.voc(asins, site) if asins else ([], ["没有竞品可查"])
            agg = sop.voc_aggregate(says)
            result["voc"] = {**agg, "asked": len(asins),
                             "summaries": [{"asin": x["asin"], "summary": x["summary"]} for x in says if x.get("summary")]}
            ctx.step("voc", _status(agg["products_covered"], max(1, len(asins))),
                     f"{agg['products_covered']}/{len(asins)} 个竞品有买家声音" + ("；" + errs[0] if errs else ""))

        # ⑤ 利润测算
        ctx.step("profit", "running")
        term = detail.get("keyword_cn") or main_kw
        if "sourcing" not in caps:
            items, err = [], f"{meta['source_label']} 没有 1688 货源价，采购价按画像里填的算"
        else:
            items, err = (await s.sourcing(term)) if term else ([], "没有可用的货源搜索词")
        if err:
            warnings.append(err)
        cny_market = sop.trimmed_median([i["price_cny"] for i in items])
        rate = await fx.cny_per(inp["currency"])
        profit = sop.profit_model(
            profile=profile, band=band, all_products=products, purchase_cny_market=cny_market,
            fx_cny_per_unit=rate["rate"], keyword=detail, return_rate=report.get("return_rate"),
            new6m_avg_units=new6m.get("avg_units"),
            no_sourcing="" if "sourcing" in caps else f"{meta['source_label']} 没有 1688 货源价")
        result["sourcing"] = {"term": term, "items": items[:20], "median_cny": cny_market, "fx": rate}
        result["profit"] = profit
        note = "；".join(profit["missing"]) if profit["missing"] else ("用的是旧汇率" if rate["stale"] else "")
        ctx.step("profit", "ok" if profit["ok"] else ("partial" if profit["price"] is not None else "nodata"), note)

        # ⑥ 风险排查
        ctx.step("risk", "running")
        if profile.get("patents") and "patents" in caps and main_kw:
            pats, err = await s.patents(main_kw)
            if err:
                warnings.append(err)
            result["risk"] = {"patents": pats, "patents_checked": err is None, "recent_patents": _recent_patents(pats)}
            ctx.step("risk", "ok" if err is None else "error", err or f"{len(pats)} 件相关专利")
        else:
            result["risk"] = {"patents": [], "patents_checked": False, "recent_patents": None}
            ctx.step("risk", "partial", "没查专利（画像里关掉了）" if not profile.get("patents")
                     else ("没查专利" if "patents" in caps else f"{meta['source_label']} 没有专利检索"))
        meta["spent"] = s.spent()

    # ⑦ 交叉验证（各家统一口径的关键词指标）
    result["cross"] = None
    if not meta.get("cross", True):          # 老任务没有这个字段：当时都做交叉验证
        ctx.step("cross", "skipped", f"只用 {meta['source_label']}（数据源选「全部已接的」才做交叉验证）")
    else:
        await _cross_step(ctx, meta, result, main_kw, site)

    # ⑧ 评分结论
    ctx.step("score", "running")
    m = {
        "top100_units": result["market"]["top100_units"],
        "search_volume": detail.get("search_volume"),
        "top3_product_share": result["competition"]["top3_product_share"],
        "amazon_share": result["competition"]["amazon_share"],
        "avg_reviews": result["competition"]["avg_reviews"],
        "low_review_share": result["competition"]["low_review_share"],
        "new6m_share": new6m.get("share"),
        "category_yoy": result["market"]["category_yoy"],
        "keyword_yoy": result["keywords"]["keyword_yoy"],
        "season_ratio": season.get("ratio"),
        "margin": profit.get("margin"),
        "return_rate": result["market"]["return_rate"],
        "china_share": result["competition"]["china_share"],
        "recent_patents": result["risk"]["recent_patents"],
    }
    result["metrics"] = m
    result["score"] = sop.score_report(m, profile)
    ctx.step("score", "ok", f"{result['score']['total']} 分 · {result['score']['verdict_text']}"
             if result["score"]["total"] is not None else result["score"]["verdict_text"])

    # ⑨ AI 解读（失败不影响报告成立）
    ctx.step("ai", "running")
    result["ai"] = await _ai(result, str((meta.get("input") or {}).get("agent") or ""))
    ctx.step("ai", "ok" if result["ai"].get("text") else "error", result["ai"].get("error") or "")

    result["warnings"] = [w for w in dict.fromkeys(warnings) if w][:20]
    result["generated_at"] = _now()
    result["spent"] = meta["spent"]
    # 扣的是什么（点 / 次 / 积分）、这家和 Sorftime 口径不同的地方：报告页照实写
    spec = sources.REGISTRY.get(meta["source"])
    result["unit"] = spec.unit if spec else "点"
    result["source_notes"] = list(spec.notes) if spec else []
    return result


def _facts(result: Dict[str, Any]) -> Dict[str, Any]:
    """给 AI 的事实包：只放算好的数，不放原始大 JSON。"""
    score = result["score"]
    comp = result.get("competition") or {}
    return {
        "类目": result["input"].get("name"), "站点": result["input"]["site"], "币种": result["input"]["currency"],
        "主数据源": result.get("source_label") or result.get("source") or "未知",
        "结论": score["verdict_text"], "总分": score["total"],
        "五维": {d["label"]: {"分": d["score"], "依据": [f"{p['label']} {p['value']}" for p in d["parts"]]}
               for d in score["dims"]},
        "红线": [f"{r['label']} {r['value']}（红线 {r['threshold']}）" for r in score["red_lines"]],
        "价格带": [{"区间": f"{b['lo']}-{b['hi']}", "销量占比%": b["share"], "效率": b["efficiency"]}
                for b in comp.get("price_bands") or []],
        "头部竞品": [{"品牌": p["brand"], "价格": p["price"], "月销": p["units"], "评论": p["reviews"],
                  "评分": p["rating"], "上架": p["online_date"]} for p in (result.get("competitors") or [])[:10]],
        "买家痛点": [{"主题": r["topic"], "负面提及": r["negative"], "负面率%": r["neg_rate"], "例": r["sample"][:120]}
                 for r in (result.get("voc") or {}).get("pains", [])[:8]],
        "买家卖点": [{"主题": r["topic"], "正面提及": r["positive"]} for r in (result.get("voc") or {}).get("drivers", [])[:6]],
        "主关键词": (result.get("keywords") or {}).get("main"),
        "核心词": [{"词": k["keyword"], "月搜索": k["search_volume"], "CPC": k["cpc"]}
                for k in ((result.get("keywords") or {}).get("category_keywords") or [])[:10]],
        "旺季月份": ((result.get("keywords") or {}).get("season") or {}).get("peaks"),
        "利润": {"单件利润": result["profit"]["unit_profit"], "测算利润率%": result["profit"]["margin"],
               "广告前贡献": result["profit"].get("pre_ad_contribution"),
               "广告前贡献率%": result["profit"].get("pre_ad_rate_pct"),
               "口径": "广告前贡献 = 售价 − 佣金 − FBA配送费 − 采购价 − 头程，除以售价得贡献率。"
                       "单件利润再扣有数据的广告和退货损失。按未舍入值计算。",
               "未计入单件利润": [l["label"] for l in result["profit"]["lines"]
                                if l["key"] in ("ads", "returns") and l["value"] is None],
               "明细": [f"{l['label']} {l['value']}（{l['basis']}：{l['note']}）" for l in result["profit"]["lines"]],
               "三档月销": [f"{s['label']} {s['units']} 件/月，月利润 {s['monthly_profit']}" for s in result["profit"]["scenarios"]],
               "首批资金": result["profit"]["first_batch_capital"], "回本月数": result["profit"]["payback_months"],
               "缺项": result["profit"]["missing"]},
        "整个类目洞察": category_insight.facts(result.get("category_insight")),
        "近5年相关专利": (result.get("risk") or {}).get("recent_patents"),
        "专利样例": [p["title"] for p in (result.get("risk") or {}).get("patents", [])[:5]],
    }


async def _ai(result: Dict[str, Any], agent: str = "") -> Dict[str, Any]:
    facts = json.dumps(_facts(result), ensure_ascii=False, indent=1)
    prompt = (
        "你是亚马逊选品顾问。下面是一个细分市场按选品 SOP 算好的事实（数字全部由程序从数据源取得并计算）。"
        "请用中文 Markdown 写一份给运营负责人看的解读，结构固定为：\n"
        "## 一句话结论\n（必须与给定结论一致，不许改判）\n"
        "## 差异化方向\n（3~5 条，每条对应一个具体的买家痛点或价格带空档，写清楚改什么、依据哪个数）\n"
        "## 定价与卖点\n## 主要风险与需要人工核实的事\n（专利、认证、季节、估算项）\n"
        "## 下一步行动\n（编号列表 1. 2. 3.，不要用 [ ] 勾选框：打样、测款数量、首批备货、需要补的数据）\n"
        "规则：只引用下面给出的数字，没有的数不要编；不要承诺销量或利润；总长不超过 900 字。"
        "引用数字时标明字段、数据来源与估算项。区分广告前贡献率和测算利润率，均不能当作报表毛利率。"
        "评分和红线中沿用的毛利率标签指测算利润率。缺项列为未知，不按零处理。竞品卖点只能作为待验证方向。"
        "「整个类目洞察」是整个类目的口径（不只 Top100），引用时写明，别和 Top100 的数混成一个口径。\n\n"
        f"事实：\n{facts}"
    )
    try:
        # agent 为空 = 跟随全局智能体；和报告引擎同一个入口（指定的那家用不了就报错，不换别家顶替）
        from app.services.insight.ai import generate
        provider, text = await asyncio.wait_for(generate(prompt, agent), AI_TIMEOUT_S)
        return {"text": text.strip(), "provider": provider, "error": None}
    except asyncio.TimeoutError:
        return {"text": "", "provider": None, "error": f"AI 超过 {int(AI_TIMEOUT_S)} 秒没写完，评分和数据不受影响"}
    except Exception as exc:  # noqa: BLE001 — 主脑不在线时报告照样成立
        return {"text": "", "provider": None, "error": str(exc)[:300]}
