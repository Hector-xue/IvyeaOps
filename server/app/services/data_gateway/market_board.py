"""网页大盘。精准标题结果按词存储，细类 BSR 按真实节点存储。旧模糊样本不参与计算。"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy, store
from . import cache, market_ranks, member, routing, service, sprite_rank, state, views


def _day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def _volume(data):
    try:
        return service.project("search_volume", data)["search_volume"]
    except ServiceError:
        return None


def address(rev, site, key, category=False):
    method = "market_category_bsr_v2" if category else "market_title_exact_v2"
    return cache.address(member.SPRITE, rev, method, key.strip().casefold(), site)


def _fresh(rev, site, key, category=False):
    if not key:
        return None
    return cache.get(address(rev, site, key, category), cache.schedule()[routing.ASIN] * policy.DAY)


def _path(rev, site, query, batch):
    with state.db() as c:
        selected = c.execute("SELECT path FROM web_market_choice WHERE rev=? AND site=? AND term=?",
                             (rev, site, query.strip().casefold())).fetchone()
    # 指定过节点之后即使精准搜索的商品分布变化，也不悄悄改到另一个节点。
    return selected[0] if selected else batch.get("path", "")


def choose(rev, site, query, path):
    pair = _fresh(rev, site, query)
    if not pair or path not in {c["path"] for c in pair[0]["choices"]}:
        raise ServiceError(409, "当前站点的类目候选已变化，请刷新")
    with state.db(True) as c:
        grant = member._get(c, member.SPRITE)
        if not grant["enabled"] or grant["node"] != member.BUILTIN or grant["rev"] != rev:
            raise ServiceError(409, "账号已更换，请刷新页面")
        if c.execute("SELECT 1 FROM web_refresh WHERE rev=? AND site=? AND scope='market' AND status IN ('running','queued')",
                     (rev, site)).fetchone():
            raise ServiceError(409, "请等当前榜单更新完再切换类目")
        c.execute("INSERT OR REPLACE INTO web_market_choice VALUES(?,?,?,?)",
                  (rev, site, query.strip().casefold(), path))
        c.execute("UPDATE web_refresh SET status='idle',detail='',updated=0 WHERE scope='market' AND site=? AND rev=?",
                  (site, rev))


def has_sample(rev, query, site):
    return bool(_fresh(rev, site, query))


def _groups(rev, site):
    from app.services.watchlist.asins import list_watch

    groups = {"own": set(), "competitor": set()}
    preview = views.Preview(member.SPRITE, routing.ASIN)
    if preview.revision == rev:
        for item in list_watch(member.SPRITE):
            if item["marketplace"] != site or item["kind"] not in groups:
                continue
            asin = item["asin"]
            group = groups[item["kind"]]
            group.add(asin)
            data, _ = preview.read(asin, site)
            if data and data.get("parent_asin"):
                group.add(data["parent_asin"])
    return groups


def _category(rows, prev):
    from app.services import category_service
    from app.services.watchlist.category import rank_changes

    def ranks(sample):
        return {r["parent_asin"]: r["rank"] for r in sample}

    products = [{"price": r.get("price"), "est_sales": r["units"]} for r in rows]
    prices = [p["price"] for p in products if p["price"] is not None]
    bands = category_service._price_bands(products)
    if len(prices) == 1:
        bands.append({"label": f"${prices[0]:.2f}", "min": prices[0], "max": prices[0], "count": 1,
                      "sales": sum(p["est_sales"] for p in products if p["price"] is not None)})
    unpriced = [p["est_sales"] for p in products if p["price"] is None]
    if unpriced:
        bands.append({"label": "未标价", "min": None, "max": None, "count": len(unpriced), "sales": sum(unpriced)})
    return {
        "summary": {
            "count": len(rows),
            "total_sales": sum(r["units"] for r in rows),
            "avg_price": round(sum(prices) / len(prices), 2) if prices else None,
        },
        "bands": bands,
        "changes": rank_changes(ranks(prev), ranks(rows)),
    }


def _panel(history, groups, volumes, path, *, keyword=False):
    points = {day: {"day": day, "search_volume": val, "total_sales": None} for day, val in volumes.items()}
    means = {kind: [] for kind in groups}
    panel = {**means}
    previous = []
    for batch, stamp in history:
        if not keyword and batch["path"] != path:
            continue
        rows, related = market_ranks.split(batch, path, keyword=keyword)
        panel.update(sample=rows, related=related, fetched=stamp, coverage={k: batch[k] for k in
                     ("pages", "scanned", "available", "changing", "positions") if k in batch})
        if not keyword:
            ranks = {r["rank"] for r in rows}
            panel["coverage"].update(positions=len(ranks), missing=sorted(set(range(1, 101)) - ranks))
        if not rows:
            continue
        day = _day(stamp)
        total = sum(r["units"] for r in rows)
        points[day] = {"day": day, "search_volume": volumes.get(day), "total_sales": total}
        for kind, ids in groups.items():
            values = [r["units"] for r in rows if r["asin"] in ids or r["parent_asin"] in ids]
            if values:
                means[kind].append({"day": day, "value": round(sum(values) / len(values), 1)})
        panel["prior"] = previous
        previous = rows
    prior = panel.pop("prior", [])
    if panel.get("sample"):
        rows = panel["sample"]
        panel["category"] = _category(rows, prior)
        total = panel["category"]["summary"]["total_sales"]
        panel["sample"] = [{**row, "share": round(100 * row["units"] / total, 3) if total else None} for row in rows]
    panel["points"] = [points[k] for k in sorted(points)]
    return panel


def snapshot(result, query, saved):
    rev, site = result["rev"], result["site"]
    if saved:
        result["plan_query"] = saved["query"]
    query = query.strip() or result.get("job_query") or result.get("plan_query")
    if not query or not warehouse.enabled():
        return
    result["query"] = query
    def observations(addr):
        if result.get("history_only"):
            return cache.saved_sprite(addr, rev, series=True)
        return store.observations(addr[0], days=365)

    key = cache.address(member.SPRITE, rev, routing.KEYWORD, query, site)
    volumes = {_day(stamp): _volume(data["data"]) for data, stamp in observations(key)}
    terms = observations(address(rev, site, query))
    groups = _groups(rev, site)
    path = ""
    if terms:
        batch, stamp = terms[-1]
        path = _path(rev, site, query, batch)
        result["choices"] = batch["choices"]
        result["exact"] = _panel(terms, groups, volumes, path, keyword=True)
        if not result.get("history_only") and not _fresh(rev, site, query):
            result["expired"] = True
    history = observations(address(rev, site, path, True)) if path else []
    result.update(_panel(history, groups, volumes, path))
    if path:
        result["node_path"] = path
        result["node_id"] = path.split(":")[-1]
        name = next((c["name"] for c in batch["choices"] if c["path"] == path), "")
        result["category_name"] = name or next((r["category_name"] for r in result.get("sample", [])), "")
        if history and not result.get("history_only") and not _fresh(rev, site, path, True):
            result["expired"] = True


def targets(job):
    from app.services.watchlist.market import list_market_watch

    query, site = job["query"], job["site"]
    if not query:
        raise ServiceError(409, "请重新选择品类词")
    monitored = any(it["marketplace"] == site and it["query"] == query for it in list_market_watch(member.SPRITE))
    tasks = []
    exact = _fresh(job["rev"], site, query)
    if not job.get("missing_only") or not exact:
        tasks.extend([("sample", query), ("category", query)])
    elif (path := _path(job["rev"], site, query, exact[0])) and not _fresh(job["rev"], site, path, True):
        tasks.append(("category", query))
    if monitored:
        preview = views.Preview(member.SPRITE, routing.KEYWORD)
        if preview.revision == job["rev"] and not preview.read(query, site)[0]:
            tasks.append(("volume", query))
        if job.get("missing_only"):
            from app.services.watchlist.asins import list_watch

            preview = views.Preview(member.SPRITE, routing.ASIN)
            watched = dict.fromkeys(
                it["asin"]
                for it in list_watch(member.SPRITE)
                if it["marketplace"] == site and it["kind"] in ("own", "competitor")
            )
            if preview.revision == job["rev"]:
                tasks.extend(("asin", asin) for asin in watched if not preview.read(asin, site)[0])
    return tasks


def _current(c, job):
    return c.execute(
        "SELECT 1 FROM web_refresh WHERE run=? AND status='running' AND rev=?", (job["run"], job["rev"])
    ).fetchone()


async def read(job, task):
    kind, query = task
    rev, site = job["rev"], job["site"]
    if kind == "asin":
        data = await service.lookup(
            routing.ASIN,
            asin=query,
            source=job["source"],
            site=site,
            actor="warehouse-refresh",
            revision=rev,
            workbench=True,
        )
        if not data["persisted"]:
            raise ServiceError(503, "未能写入本机数据仓")
        return "已保存监控商品"
    if kind == "volume":
        data = await service.lookup(
            routing.KEYWORD,
            keyword=query,
            source=job["source"],
            site=site,
            actor="warehouse-refresh",
            revision=rev,
            workbench=True,
        )
        if not data["persisted"]:
            raise ServiceError(503, "未能写入本机数据仓")
        if _volume(data["data"]) is None:
            raise ServiceError(422, "本次网页未显示月搜索量")
        return "已保存搜索量"
    grant = member.permission(member.SPRITE)
    if grant["rev"] != rev:
        raise ServiceError(409, "请核对卖家精灵账号")
    is_category = kind == "category"
    path = ""
    if is_category:
        exact = _fresh(rev, site, query)
        if not exact:
            raise ServiceError(409, "未能核对精准匹配商品，已保留原榜单")
        path = _path(rev, site, query, exact[0])
        if not path:
            return "请选择细分类目"
        if job.get("missing_only") and _fresh(rev, site, path, True):
            return "已复用同一细类的排行榜"

    def progress(number, scanned, total):
        label = "小类排名" if is_category else "精准匹配"
        with state.db(True) as c:
            if not c.execute("""UPDATE web_refresh SET detail=?,updated=? WHERE run=? AND status='running' AND rev=?""",
                             (f"{label} · 第 {number} 页 · {scanned} / {total} 条", time.time(), job["run"], rev)).rowcount:
                raise sprite_rank.ReadUnavailable(409, "已停止后续读取")

    with member.market_read(job["run"]):
        raw = await sprite_rank.fetch(grant, site, progress, query="" if path else query, path=path)
    batch = market_ranks.ranked(raw, path) if path else market_ranks.precise(raw, query)
    addr = address(rev, site, path or query, is_category)
    stamp = time.time()
    with state.db(True) as c:
        current = member._get(c, member.SPRITE)
        if (not _current(c, job) or not current["enabled"]
                or any(current[k] != grant[k] for k in ("rev", "changed", "node"))):
            raise ServiceError(409, "查询停止或授权已变更")
        if not cache.remember(addr, batch, stamp):
            raise ServiceError(503, "榜单写入本机数据仓失败")
        if path:
            c.execute("UPDATE web_market SET node=?,fetched=? WHERE site=? AND rev=? AND query=?",
                      (path, stamp, site, rev, query))
    return f"已读取 {batch['pages']} 页，核对 {len(batch['rows'])} 个父体"
