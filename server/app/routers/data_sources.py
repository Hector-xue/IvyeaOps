"""自定义数据源（MCP / REST）的增删改 + 探测 + 试跑，以及数据仓（开关 / 统计 / 清空）。

内置的 Sorftime / 卖家精灵 / SIF 不归这里管 —— 它们的 key 仍在「系统配置 →
数据源」里，这个路由只处理用户自己加的源。

三个动作对应配一个数据源的三步：
  探测（probe）  连得上吗？对方有哪些工具、每个工具收什么参数
  试跑（test）   照我配的映射真调一次，看翻译出来的字段对不对
  保存（save）   存进注册表，板块的数据源下拉里立刻多一项
"""
from __future__ import annotations

from typing import Any, Dict, Literal
from fastapi import APIRouter, Depends, Query, Request, UploadFile, Form
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from app.services.data_gateway import cache, downloads, member, products, refresh, routing, service as gateway, shop as store_item, signin
from app.services.data_gateway import backfill, backfill_reports, report_jobs
from app.services.data_gateway import ad_advice, ad_tasks, report_file, shop_reports, store_boards
from app.core.errors import ServiceError
from . import warehouse_operations
from app.core.security import require_admin, require_user, require_user_info
from app.services import custom_source_registry as _registry
from app.services import mcp_oauth as _oauth
from app.services.data_source_config import (
    SourceBody,
    AutoBody,
    TestBody,
    RemapBody,
    OAuthStartBody,
)


from app.services import data_source_config as _svc

router = APIRouter()



def _callback_page(ok: bool, text: str) -> HTMLResponse:
    import html as _html
    import json as _json
    safe = _html.escape(text)
    # 要嵌进 <script>：message 里有对方回调参数原文（error_description 谁都能在链接里拼），
    # json.dumps 不转义 "</script>"，不处理就是反射型 XSS。把 < > & 和两个 JS 换行符转成 \u 转义。
    payload = (_json.dumps({"type": "ivyea-mcp-oauth", "ok": ok, "message": text}, ensure_ascii=False)
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
               .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    color = "#12a150" if ok else "#d64545"
    # 登录在新窗口里完成：通知打开它的数据源页面，然后自己关掉。被浏览器拦了关不掉就留一句话。
    return HTMLResponse(f"""<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{'已授权' if ok else '授权失败'}</title>
<style>body{{font:15px/1.7 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#fff;color:#1f2329;
display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
.b{{max-width:420px;padding:28px 32px;border:1px solid #e5e7eb;border-radius:12px}}
.t{{font-size:18px;font-weight:600;color:{color};margin-bottom:6px}}</style></head>
<body><div class="b"><div class="t">{'已授权' if ok else '授权失败'}</div><div>{safe}</div></div>
<script>try{{if(window.opener){{window.opener.postMessage({payload},location.origin);setTimeout(function(){{window.close()}},{900 if ok else 6000});}}}}catch(e){{}}</script>
</body></html>""", status_code=200 if ok else 400)


router.include_router(warehouse_operations.router)

@router.get("/data-sources")
def list_sources(_u: str = Depends(require_user)) -> Dict[str, Any]:
    return {
        "sources": _registry.list_all(redact=True),
        "member_views": member.views(),
        "capabilities": list(_registry.CAPABILITIES),
        "surfaces": list(_registry.SURFACES),
        "surface_requires": {k: list(v) for k, v in _registry.SURFACE_REQUIRES.items()},
        "prefix": _registry.PREFIX,
    }


class WarehouseSwitch(BaseModel):
    enabled: bool


@router.get("/data-sources/warehouse")
def warehouse_info(_u: str = Depends(require_user)) -> Dict[str, Any]:
    """数据仓：开没开、本月复用了几次 / 省了多少点、各类数据存多久（services/warehouse）。"""
    from app.services import warehouse
    from app.services.warehouse import policy, store
    return {"enabled": warehouse.enabled(), "stats": store.stats(),
            "ttl": [{"source": src, "tool": policy.LABELS.get(tool, tool), "days": round(sec / policy.DAY, 2)}
                    for src, tools in policy.TTL.items() for tool, sec in sorted(tools.items(), key=lambda x: x[1])]}


@router.post("/data-sources/warehouse")
def warehouse_switch(body: WarehouseSwitch, _u: str = Depends(require_user)) -> Dict[str, Any]:
    from app.core import hub_settings
    from app.services import warehouse
    hub_settings.save({warehouse.SETTING: "1" if body.enabled else "0"})
    return {"enabled": warehouse.enabled()}


@router.delete("/data-sources/warehouse")
def warehouse_clear(_u: str = Depends(require_user)) -> Dict[str, Any]:
    from app.services.warehouse import store
    return {"cleared": store.clear()}


@router.get("/data-sources/configured")
def configured_sources(surface: str = "market", _u: str = Depends(require_user)) -> Dict[str, Any]:
    """这个板块现在**真能取数**的数据源（内置的要填了密钥）。前端据此决定给不给「交叉验证」。

    只回 id 和名字，不回任何密钥信息。
    """
    return _svc.configured_sources(surface=surface)


@router.post("/data-sources")
def save_source(body: SourceBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return _svc.save_source(body=body)


@router.delete("/data-sources/{slug}")
def delete_source(slug: str, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return _svc.delete_source(slug=slug)


@router.post("/data-sources/probe")
async def probe_source(body: SourceBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return await _svc.probe_source(body=body)


@router.post("/data-sources/autoconfig")
async def autoconfig_source(body: AutoBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    """探测 + 试调 + 自动生成字段映射。

    不落盘 —— 结果回给前端，用户看过报告再点保存。自动配错了还能进「高级」里改。
    """
    return await _svc.autoconfig_source(body=body)


@router.post("/data-sources/remap")
async def remap_capability(body: RemapBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    """用指定的工具重新推断某一项能力的字段映射。

    自动挑错了或压根没认出来时的补救口。**让人挑工具是合理的，让人逐个填字段
    路径不是** —— 所以这里只接受一个工具名，映射照样由系统按真实返回推断。
    """
    return await _svc.remap_capability(body=body)


@router.post("/data-sources/test")
async def test_source(body: TestBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return await _svc.test_source(body=body)


@router.post("/data-sources/oauth/start")
async def oauth_start(body: OAuthStartBody, user: str = Depends(require_user)) -> Dict[str, Any]:
    return await _svc.oauth_start(body=body, user=user)


@router.get("/data-sources/oauth/callback", response_class=HTMLResponse)
async def oauth_callback(state: str = "", code: str = "", error: str = "", error_description: str = "",
                         user: str = Depends(require_user)) -> HTMLResponse:
    ok, text = await _svc.oauth_callback(user=user, state=state, code=code, error=error, error_description=error_description)
    return _callback_page(ok, text)


@router.get("/data-sources/oauth/status")
def oauth_status(url: str, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return _oauth.status(url)


@router.post("/data-sources/oauth/logout")
def oauth_logout(body: OAuthStartBody, _u: str = Depends(require_user)) -> Dict[str, Any]:
    return {"ok": _oauth.logout(body.url)}

class MemberGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    approved: StrictBool = False
    node: str = Field("",max_length=80)
    cap: StrictInt | None = None  # 旧客户端可继续传入，已不用于限次
    on_demand: StrictBool = False


class ShopBridge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    endpoint: str = Field("", max_length=1024)
    token: str = Field("", max_length=2048, repr=False)


class Retention(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: dict[str,StrictInt]


class ReadListing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    approved: StrictBool


@router.post("/data-sources/members/{source}/cap")
def browser_limit(source: str):
    member.registered(source)
    raise ServiceError(410, "工作台已取消每日访问上限，请刷新页面")


class RefreshCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_path: str = Field(default="", max_length=240)
    scope: Literal["paired_asin", "paired_keyword", "paired_reverse", "paired_mining", "paired_rivals", "paired_category",
                   "listing", "performance", "promotion_calendar", "settlement", "fba", "keyword", "own", "competitor", "market",
                   "campaign_1d", "campaign_7d", "campaign_14d", "campaign_30d",
                   "terms_1d","terms_7d","terms_14d","terms_30d","keywords_1d","keywords_7d","keywords_14d","keywords_30d",
                   "products_1d","products_7d","products_14d","products_30d","queries_1d","queries_7d","queries_14d","queries_30d","targets_1d","targets_7d","targets_14d","targets_30d"]
    query: str = Field(default="", max_length=120)
    site: str = ""
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    action: Literal["enable", "disable", "run", "stop", "ensure", "paired_batch"]
    items: list[str] | None = Field(default=None, min_length=1, max_length=10)
    clock: str = Field(default="08:00", max_length=5)
    zone: str = Field(default="UTC", max_length=64)


class BackfillCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start", "pause", "resume", "cancel"]
    source: Literal["api", "web"]
    revision: str = Field(min_length=1, max_length=128)
    id: str = Field(default="", max_length=24)
    start: str = Field(default="", max_length=10)
    end: str = Field(default="", max_length=10)
    kinds: list[str] = Field(default_factory=list, max_length=32)
    sids: list[StrictInt] = Field(default_factory=list, max_length=500)
    overlap: StrictInt = Field(default=14, ge=0, le=90)


@router.get("/data-sources/backfill")
def backfill_status(response: Response, source: Literal["api", "web"], id: str = "",
                    offset: int = Query(0, ge=0, le=1000000), actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return backfill.status(actor, source, id, offset)


@router.post("/data-sources/backfill")
def backfill_command(body: BackfillCommand, response: Response, actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return backfill.change(actor, **body.model_dump())


@router.get("/data-sources/backfill/report")
def backfill_report(response: Response, revision: str, kind: str, sid: int, day: str,
                    offset: int = Query(0, ge=0, le=10000), actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return backfill_reports.read(revision, kind, sid, day, offset)


@router.get("/data-sources/refresh")
def refresh_status(response: Response, scope: str, site: str = "", query: str = ""):
    response.headers["Cache-Control"] = "private, no-store"
    return refresh.get(scope, site, query)


@router.post("/data-sources/refresh")
def refresh_command(body: RefreshCommand, actor: str = Depends(require_admin)):
    return refresh.change(**body.model_dump(), actor=actor)


@router.get("/data-sources/lingxing-boards/{kind}")
def shop_board(kind: Literal["inventory", "profit", "ads", "promo"], revision: str, response: Response,
               target_days: int = 60, warn_days: int = 21, sid: int | None = None, include_ended: bool = False,
               report: Literal["auto", "campaign", "settlement", "import"] = "auto", days: int = 7, zone: str = ""):
    response.headers["Cache-Control"] = "private, no-store"
    return store_boards.read(revision, kind, target_days, warn_days, sid, include_ended, report, days, zone=zone)


@router.get("/data-sources/lingxing-reports/{kind}")
def shop_report(kind: str, revision: str, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return shop_reports.snapshot(revision, kind)


@router.post("/data-sources/lingxing-reports/{kind}/import")
def import_activities(kind: Literal["campaign", "promotion"], revision: str, upload: UploadFile, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return report_file.ingest(revision, kind, upload)


class AdRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    scope: str
    goal: float = Field(gt=0, le=1000)
    fingerprint: str = Field(pattern="^[a-f0-9]{24}$")


class AdReview(AdRequest):
    ids: list[str] | None = None
    context: StrictBool = False
    shop: str = Field(default="", max_length=200)


class AdSelection(AdRequest):
    ids: list[str] = Field(min_length=1)
    ai: StrictBool


class AdUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    action: Literal["done","cancelled","review"]
    note: str = Field(default="", max_length=500)


@router.get("/data-sources/ad-advice")
def local_advice(revision: str, scope: str, goal: float, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return ad_advice.build(revision, scope, goal)


@router.post("/data-sources/ad-advice")
async def review_local_ads(body: AdReview):
    return await ad_advice.analyze(body.revision, body.scope, body.goal, body.fingerprint, body.shop, body.ids, body.context)


@router.get("/data-sources/ad-tasks")
def local_ad_tasks(revision: str, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return ad_tasks.tasks(revision)


@router.post("/data-sources/ad-tasks")
def create_ad_tasks(body: AdSelection, actor: str = Depends(require_user)):
    return ad_tasks.create(body.revision, body.scope, body.goal, body.fingerprint, body.ids, body.ai, actor)


@router.post("/data-sources/ad-tasks/{tid}")
async def update_ad_task(tid: str, body: AdUpdate, actor: str = Depends(require_user)):
    return await ad_tasks.change(body.revision, tid, body.action, body.note, actor)


@router.get("/data-sources/lingxing-products")
def shop_products(response: Response, _user: str = Depends(require_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return products.snapshot()


@router.get("/data-sources/store-preference")
def current_store_preference(response: Response, principal: dict = Depends(require_user_info)):
    from app.services.data_gateway import store_scope
    response.headers["Cache-Control"] = "private, no-store"
    return {"source": store_scope.preferred(principal)}


class StorePreference(BaseModel):
    source: Literal["web", "api"]


@router.post("/data-sources/store-preference")
def store_preference(body: StorePreference, principal: dict = Depends(require_user_info)):
    from app.services.data_gateway import store_scope
    return store_scope.select(principal, body.source)


@router.post("/data-sources/lingxing-products")
async def read_products(body: ReadListing, response: Response, actor: str = Depends(require_user)):
    if not body.approved:
        raise ServiceError(403, "请先确认读取领星的当前商品列表")
    response.headers["Cache-Control"] = "private, no-store"
    return await products.sync(body.revision, actor)


@router.get("/data-sources/health")
def data_health(response: Response, principal: dict = Depends(require_user_info)):
    from app.services import data_health as health
    response.headers["Cache-Control"] = "private, no-store"
    return health.overview(principal)


@router.get("/data-sources/gateway")
def gateway_catalog():
    return gateway.catalog()


@router.post("/data-sources/gateway")
def gateway_ttl(body: Retention):
    return cache.update(body.days)


@router.get("/data-sources/members")
def member_sources():
    return {**gateway.overview(), "downloads": downloads.available()}


@router.get("/data-sources/warehouse-files/{kind}")
def warehouse_download(kind: Literal["guide", "windows"]):
    name, media, content = downloads.read(kind)
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/data-sources/members/{source}/login")
async def member_login(source: str, request: Request, response: Response, actor: str = Depends(require_user)):
    # 登录交互不进参数、访问日志、校验错误回显或浏览器缓存。
    import asyncio
    import json
    from urllib.parse import urlsplit
    origin = request.headers.get("origin", "")
    try:
        same_host = urlsplit(origin).netloc.lower() == request.headers.get("host", "").lower()
    except ValueError:
        same_host = False
    if not origin or (not same_host and origin not in request.app.state.allowed_origins):
        raise ServiceError(403, "请从当前工作台打开登录页")
    response.headers["Cache-Control"] = "private, no-store"
    try:
        raw = await request.body()
        if len(raw) > 16384 or request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise ValueError
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise ServiceError(422, "无效的登录操作") from None
    result = await asyncio.to_thread(signin.command, source, actor, origin, payload)
    if result.get("resume"):
        # 旧客户端也必须知道授权未完成，不能触发读取。
        response.status_code = 409
    return result


@router.post("/data-sources/members/{source}")
def member_setup(source: str, body: MemberGrant, actor: str = Depends(require_user)):
    member.configure(source, **body.model_dump(), actor=actor)
    return gateway.overview()


@router.post("/data-sources/helium10")
def register_helium():
    from app.services.data_gateway import providers
    return providers.register_helium()


@router.post("/data-sources/shop-bridge")
def shop_bridge(body: ShopBridge):
    return store_item.configure(**body.model_dump())


@router.get("/data/{capability}")
async def gateway_get(capability:str, asin:str="", keyword:str="", site:str="US", source:str="auto",
                      cache_only:bool=False, shop:str="", actor:str=Depends(require_user)):
    # 读工具和预加载不能触发专用电脑。网页查询由管理员在页面单独发起。
    return await gateway.lookup(capability, asin=asin, keyword=keyword, site=site, source=source,
                                cache_only=cache_only or source.strip().lower() in routing.WEB | routing.PRIVATE,
                                actor=actor, shop=shop)


class WebLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["web:sellersprite", "web:helium10", "web:lingxing", "rest:lingxing"]
    site: str
    asin: str = ""
    keyword: str = ""
    shop: str = ""
    workbench: StrictBool = False
    force: StrictBool = False
    revision: str | None = Field(default=None, pattern="^[a-f0-9]{16}$")


@router.post("/data/{capability}")
async def gateway_web(capability: str, body: WebLookup, actor: str = Depends(require_user)):
    return await gateway.lookup(capability, **body.model_dump(), actor=actor)


class ReportAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{16}$")
    action: Literal["inspect", "commit", "retry"]
    proof: str = Field(default="", max_length=256)
    kind: str | None = Field(default=None, max_length=48)
    currency: str | None = Field(default=None, max_length=3)
    start: str | None = Field(default=None, max_length=10)
    end: str | None = Field(default=None, max_length=10)


@router.get("/data-sources/reports")
def reports(response: Response, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
            kind: str = "", status: str = "", q: str = Query("", max_length=120),
            start: str = "", end: str = "", _actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return report_jobs.listing(offset, limit, kind, status, q, start, end)


@router.post("/data-sources/reports/upload")
def report_upload(response: Response, file: UploadFile, revision: str = Form(..., pattern="^[a-f0-9]{16}$"),
                  kind: str = Form(""), currency: str = Form(""), start: str = Form(""), end: str = Form(""),
                  actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return report_jobs.upload(actor, revision, file, kind=kind, currency=currency, start=start, end=end)


@router.post("/data-sources/reports/{id}")
async def report_command(id: str, body: ReportAction, response: Response, actor: str = Depends(require_admin)):
    response.headers["Cache-Control"] = "private, no-store"
    return await report_jobs.command(id, actor, **body.model_dump())


@router.get("/data-sources/reports/{id}/file")
def report_original(id: str, _actor: str = Depends(require_admin)):
    from urllib.parse import quote
    data, filename = report_jobs.original(id)
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")})
