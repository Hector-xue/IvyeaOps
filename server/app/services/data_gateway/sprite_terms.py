"""卖家精灵关键词挖掘、反查。固定列与主表在同一张表内逐行核对，保留覆盖范围。"""

from __future__ import annotations

import asyncio
import json
import re
import time
import zlib
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from app.core.errors import ServiceError
from app.services import warehouse
from app.services.warehouse import policy
from . import cache, member, routing, site_browser, sprite_fields, web_query
from .web_query import ReadUnavailable

ORIGIN = "https://www.sellersprite.com"
REVERSE = ORIGIN + "/v3/keyword-reverse"
MINER = ORIGIN + "/v3/keyword-miner"
SOURCE = member.SPRITE


@dataclass
class _Search:
    task: asyncio.Task
    waiters: int = 0


_pending = {}


def _require_current(grant, current):
    # 同账号重新授权可沿用历史数据，但旧的等待者和读取线程不能继续工作。
    if not current["enabled"] or any(grant[k] != current[k] for k in ("rev", "changed", "node")):
        raise ServiceError(409, "卖家精灵授权已更换")


async def _shared(key, fetch):
    search = _pending.get(key)
    if search is None:
        search = _pending[key] = _Search(asyncio.create_task(fetch()))
    search.waiters += 1
    try:
        return await asyncio.shield(search.task)
    finally:
        search.waiters -= 1
        if not search.waiters:
            del _pending[key]
            if not search.task.done():
                search.task.cancel()
                await asyncio.gather(search.task, return_exceptions=True)
            elif not search.task.cancelled():
                # 查询恰好在最后一位调用者取消时失败，也要接收它的异常。
                search.task.exception()


_GRID = r"""()=>{
const visible=e=>e&&e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
const candidates=[];
for (const grid of [...document.querySelectorAll('.el-table')].filter(visible)){
 const header=grid.querySelector('.el-table__header-wrapper table'), body=grid.querySelector('.el-table__body-wrapper table');
 if(!header||!body||[...grid.querySelectorAll('.el-loading-mask')].some(visible))continue;
 const names=[...header.querySelectorAll('th:not(.gutter)')].map(e=>e.innerText.trim().replace(/\s+/g,'').replace(/数据解释(?:展示\d+条相关产品)?$/,''));
 const word=names.indexOf('关键词'),volume=names.findIndex(x=>/^月搜索量\/?增长率$/.test(x));
 if(word<0||volume<0)continue;
 const fixed=grid.querySelector('.el-table__fixed .el-table__fixed-body-wrapper table');
 const rows=[...body.tBodies[0].rows].filter(visible),side=fixed?[...fixed.tBodies[0].rows].filter(visible):rows;
 if(!rows.length||rows.length!==side.length||rows.length>1000)continue;
 const out=[];
 for(let i=0;i<rows.length;i++){
  const tr=rows[i], other=side[i];
  if(tr.cells.length!==names.length||!other.cells[word]||Math.abs(tr.getBoundingClientRect().top-other.getBoundingClientRect().top)>3)return null;
  const label=other.cells[word],tag=label.querySelector('.info .title span.el-tooltip');
  const term=(tag||label).innerText.trim().split('\n')[0].trim();
  if(!term||term.length>120)return null;
  const item={term,volume:tr.cells[volume].innerText.trim()};
  for(const k of ['PPC竞价','PPC竞价精准','PPC竞价/精准','PPC竞价精准词组精准广泛','自然排名','广告排名','月购买量','流量词类型','SPR','展示量/点击量','展示量点击量','需供比/商品数','需供比商品数','标题/密度','标题密度','广告/竞品数','广告竞品数','ABA月排名周排名']){
   const j=names.indexOf(k);if(j>=0)item[k]=tr.cells[j].innerText.trim().slice(0,150);
  }
  out.push(item)
 }
 candidates.push(out);
}
const pagers=[...document.querySelectorAll('.el-pagination')].filter(visible).map(p=>{
 const m=p.innerText.match(/([\d,]+)\s*-\s*([\d,]+)\s*\/\s*([\d,]+)/);
 return m?m.slice(1).map(s=>Number(s.replace(/,/g,''))):null;
});
const conflict=new Set(pagers.map(p=>JSON.stringify(p))).size>1;
return candidates.length===1?{rows:candidates[0],bounds:pagers[0]||null,conflict}:null
}"""


def normalize(row):
    word = row["term"].strip()
    if not sprite_fields.valid_text("word", word) or len(word) > 120:
        raise ReadUnavailable(409, "无法核对关键词字段")
    row = dict(row)
    for key, alias in (
        ("PPC竞价精准", "PPC竞价/精准"),
        ("展示量点击量", "展示量/点击量"),
        ("需供比商品数", "需供比/商品数"),
    ):
        if key in row:
            row[alias] = row[key]
    fields = sprite_fields.fields({**row, "月搜索量/增长率": row["volume"]}, "keyword", False)
    volume = sprite_fields._num(row["volume"].split("\n")[0], "search_volume")
    result = {
        **fields,
        "keyword": word,
        "search_volume": volume,
        "bid": fields.get("ppc_bid"),
        "kind": row.get("流量词类型", "").replace("\n", " ")[:60],
        "words": len(word.split()),
        "click_conversion": None,
        "acos": None,
        "growth_12m": None,
        "growth_3m": None,
        "peak": [],
        "bid_range": "",
        "organic_time": "",
        "ad_time": "",
    }
    for col, key in (("自然排名", "organic"), ("广告排名", "ad")):
        m = re.search(r"第\s*(\d+)\s*页[,，]\s*(\d+)\s*/\s*(\d+)", row.get(col, ""))
        result[key] = dict(zip(("page", "pos", "of"), map(int, m.groups()))) if m else None
    return result


def _read(page, query, site, reverse, check, batches=None, *, full=False, progress=None):
    from ivyea_agent.desk.member import mapping

    target = REVERSE if reverse else MINER
    if not reverse:
        page = site_browser._QueryPage(page, site, "sellersprite", check)
    page.goto(target, wait_until="domcontentloaded", timeout=30000)
    web_query.wait_for_sprite(page, target, site, check)
    if reverse:
        box = page.locator('input[placeholder*="单个ASIN"]:visible')
        box.wait_for(timeout=16000)
        select = page.locator(".el-select input:visible").first
        labels = {site, *mapping.SITES.get(site, ()), mapping.DOMAINS[site]}
        labels.update(n + "站" for n in list(labels))
        if select.input_value().strip() not in labels:
            select.click()
            page.locator(".el-select-dropdown__item:visible").filter(
                has_text=re.compile(r"^\s*(?:" + "|".join(map(re.escape, labels)) + r")\s*$")
            ).click()
        button = page.get_by_role("button", name="立即查询", exact=True)
    else:
        box, button = web_query._controls(page, "keyword", site, target, check)

    def guard():
        check()
        guest = web_query._sprite_guard(page, target, site, selecting=reverse)
        if guest:
            raise site_browser.LoginExpired(409, "卖家精灵要求登录，请重新授权")
        if reverse and select.input_value(timeout=12000).strip() not in labels:
            raise ReadUnavailable(409, "未能核对卖家精灵站点")

    guard()
    before = site_browser.grid_signature(page.evaluate(_GRID))
    box.fill(query)
    guard()
    if box.input_value(timeout=12000).strip() != query:
        raise ReadUnavailable(409, "查询条件改变")
    check()
    button.click()
    rows, seen, has_volume = [], set(), False
    total = None
    while True:
        prev = None
        for _ in range(68):
            page.wait_for_timeout(450)
            guard()
            if reverse and parse_qs(urlsplit(page.url).query).get("q") != [query]:
                continue
            grid = page.evaluate(_GRID)
            signature = site_browser.grid_signature(grid)
            if (
                grid
                and signature != before
                and signature == prev
                and (not grid["bounds"] or grid["bounds"][0] == len(seen) + 1)
            ):
                break
            prev = signature
            del grid
        else:
            raise ReadUnavailable(409, "词表没有稳定显示，已保留原有数据。请核对站点与查询条件")
        guard()
        if box.input_value(timeout=12000).strip() != query:
            raise ReadUnavailable(409, "反查或挖掘的查询条件发生变化")
        bounds = grid["bounds"]
        if grid.get("conflict"):
            raise ReadUnavailable(409, "网页显示了互相矛盾的关键词分页，已保留原有数据")
        if total is not None and not bounds:
            raise ReadUnavailable(409, "关键词分页标记丢失，已保留原有数据")
        if bounds:
            first, last, size = bounds
            if (total is not None and total != size) or last - first + 1 != len(grid["rows"]) or last > size:
                raise ReadUnavailable(409, "关键词分页与实际行数不一致")
            total = size
        batch = []
        for raw in grid["rows"]:
            row = normalize(raw)
            key = row["keyword"].casefold()
            if key in seen:
                raise ReadUnavailable(409, "关键词分页存在重复，已保留原有数据")
            seen.add(key)
            has_volume |= row["search_volume"] is not None
            batch.append(row)
        if batches is None:
            rows.extend(batch)
        else:
            # 浏览器存活期间，每页仅保留压缩后的已核对字段和去重索引。
            # 网页没有跨会话快照标识，不把中断前后的散页拼成完整结果。
            batches.append(zlib.compress(json.dumps(batch, ensure_ascii=False).encode(), 1))
        del batch
        # 挖掘用于扩充种子词，保留结果页实际覆盖。反查跟随可用分页读到末尾。
        if progress:
            progress(len(seen), total)
        if full and (not bounds or total > 20000):
            raise ReadUnavailable(409, "无法确认完整词表或超过两万行")
        if (not reverse and not full) or not bounds or last == total:
            break
        pager = page.locator(".el-pagination:visible").first
        nxt = pager.locator("button.btn-next:visible:enabled")
        if nxt.count() != 1:
            break
        before = signature
        del grid
        site_browser.prepare_sprite_page(page, check)
        guard()
        nxt.click()
    if not reverse and query.casefold() not in seen:
        raise ReadUnavailable(409, "未找到与输入完全相同的关键词，请核对原词")
    if not has_volume:
        raise ReadUnavailable(409, "未能核实月搜索量列，已保留上一次数据")
    return {"rows": rows, "total": total, "complete": total == len(seen), "site": site, "query": query}


async def ready(grant):
    end = time.monotonic() + member.TERMS_TIMEOUT
    while time.monotonic() < end:
        cfg = member.permission(SOURCE)
        _require_current(grant, cfg)
        if not warehouse.enabled():
            raise ServiceError(409, "账号或数据仓已变化，已停止取数")
        with member._db() as c:
            active = c.execute(
                "SELECT 1 FROM dispatch WHERE source=? AND status='running' AND started>?",
                (SOURCE, time.time() - member.duration(SOURCE) - 20),
            ).fetchone()
        wait = cfg["next"] - time.time()
        if not active and wait <= 0:
            return
        await asyncio.sleep(2 if active else min(4, wait + 0.1))
    raise ServiceError(409, "卖家精灵仍有查询在执行，请稍后再试")


async def get(grant, query, site, *, reverse=False, force=False):
    name = routing.ASIN if reverse else routing.KEYWORD
    query, site = routing.normalize(name, query if reverse else "", "" if reverse else query, site)
    if not member.direct(SOURCE, grant) or site not in member.SITES or not warehouse.enabled():
        raise ServiceError(409, "请检查卖家精灵授权和站点")
    _require_current(grant, member.permission(SOURCE))
    addr = cache.address(SOURCE, grant["rev"], "web_reverse" if reverse else "web_mining", query.casefold(), site)
    hit = None if force else cache.get(addr, cache.schedule()[name] * policy.DAY)
    if hit:
        _require_current(grant, member.permission(SOURCE))
        cache.hit(SOURCE, 0)
        return {**hit[0]["data"], "fetched": hit[1], "cached": True}
    key = asyncio.get_running_loop(), addr[0], grant["changed"]

    async def fetch():
        await ready(grant)

        def read(session, check):
            from ivyea_agent.desk.member import browser
            try:
                saved = json.loads(session)
                batches = [] if reverse else None
                with site_browser.window(SOURCE, storage=saved["storage"]) as page:
                    check()
                    data = _read(page, query, site, reverse, check, batches)
                    check()
                    saved["storage"] = site_browser.capture_session("sellersprite", page)
                if batches:
                    for block in batches:
                        check()
                        data["rows"].extend(json.loads(zlib.decompress(block)))
                return data, json.dumps(saved)
            except ServiceError:
                raise
            except browser.Halt as exc:
                site_browser.check_warning(exc)
                if any(word in str(exc) for word in ("登录", "验证", "警告")):
                    raise ServiceError(409, "卖家精灵要求登录或验证，请在我的账号重新授权") from None
                raise ReadUnavailable(409, "无法核实词表页面或站点，请检查查询条件") from None
            except Exception as exc:
                raise ReadUnavailable(
                    409, "词表加载或站点核对失败，请检查卖家精灵页面和登录状态", type(exc).__name__
                ) from None

        claim = member._reserve(SOURCE, grant, time.time())
        data = await member._browser(SOURCE, grant, claim, read, timeout=member.TERMS_TIMEOUT)
        _require_current(grant, member.permission(SOURCE))
        now = time.time()
        related = []
        if not reverse:
            from .providers import card

            main = next(r for r in data["rows"] if r["keyword"].casefold() == query.casefold())
            if main["search_volume"] is not None:
                metrics = {
                    "monthly_search_volume": main["search_volume"],
                    **{k: main[k] for k in sprite_fields.EXTRA["keyword"] if k in main},
                }
                other = cache.address(SOURCE, grant["rev"], routing.KEYWORD, query, site)
                related.append((*other, {
                    "data": card(SOURCE, routing.KEYWORD, query, site, metrics),
                    "channel": "visible-grid",
                    "revision": 1,
                    "warnings": [],
                }))

        def preserve_complete(old):
            if old["data"].get("complete"):
                raise ServiceError(409, "反查分页未读完，已保留上次完整词表")

        # 与撤权串行。同一网页访问只登记一次，整张词表、主词卡片和日观测一起提交。
        with member._db(True) as db:
            _require_current(grant, member._get(db, SOURCE))
            if not cache.remember(addr, {"data": data, "channel": "visible-grid", "revision": 1}, now,
                                  related=related,
                                  verify_previous=preserve_complete if reverse and not data["complete"] else None):
                raise ServiceError(503, "本机词表保存失败")
        return {**data, "cached": False, "fetched": now}

    result = await _shared(key, fetch)
    _require_current(grant, member.permission(SOURCE))
    return result
