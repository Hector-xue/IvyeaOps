"""Controlled IvyeaOps tool bridge for embedded IvyeaAgent chat.

The local IvyeaAgent process should not import or know IvyeaOps internals.
Instead, Ops exposes a short-lived, signed bridge token and this registry of
safe board actions. Each tool declares its board permission and parameter
schema; execution rehydrates the principal into ``current_user`` so existing
per-user storage and permission boundaries still apply.
"""
from __future__ import annotations

import inspect
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Union

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from app.core import permissions as module_permissions
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import ops_arguments
from app.services.tool_outcome import HINTS, clean_errors, exception_code, ops_state, safe_detail
from app.services.capabilities import cards, grants, policy, registry, results, table, tasks
from app.services.agent_context import bound_workspace_roots as _show_image_roots
from app.services.agent_context import current_principal as _principal
from app.services.capabilities.invoke import InvokeError, invoke

logger = logging.getLogger("ivyea.services.ops_tools")

_BRIDGE_SALT = "ivyea-ops.ivyea-agent.bridge"
_serializer = URLSafeTimedSerializer(settings.secret_key, salt=_BRIDGE_SALT)


Handler = Callable[[dict[str, Any]], Union[Any, Awaitable[Any]]]


@dataclass(frozen=True)
class OpsTool:
    name: str
    module: str
    title: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    destructive: bool = False
    long_running: bool = False
    argument_model: type[ops_arguments.Arguments] | None = None

    @classmethod
    def typed(cls, name: str, module: str, title: str, description: str,
              model: type[ops_arguments.Arguments], handler: Handler, **options: Any) -> OpsTool:
        return cls(name, module, title, description, model.model_json_schema(), handler,
                   argument_model=model, **options)


def issue_bridge_token(mode: str = "none", principal: dict[str, Any] | None = None) -> str:
    """给 agent 的这一轮签一个桥令牌。

    **档位写进令牌**，由 ops 按它拦，不看 agent 自己怎么说 —— 以前权限判断全在
    agent 那一侧，且只在"有人可问"时才判，于是只读档反而什么都拦不住。
    """
    if mode not in policy.MODES or mode == "user":
        mode = "none"
    from app.core.security import current_session
    return _serializer.dumps({"principal": principal or _principal(), "mode": mode,
                              "session": current_session.get(),
                              "jti": grants.new_jti(), "iat": int(time.time())})


def mode_from_payload(payload: dict[str, Any]) -> str:
    """对话请求里的 plan_mode + approval → 桥令牌的档位。与 agent 的归一规则一致：
    没写 plan_mode 按只读算，认不出的 approval 也按只读算。"""
    plan = payload.get("plan_mode")
    if plan is None or bool(plan):
        return "none"
    wire = str(payload.get("approval") or "none").strip().lower()
    return wire if wire in ("remote", "auto") else "none"


@dataclass(frozen=True)
class BridgeContext:
    principal: dict[str, Any]
    mode: str
    jti: str
    session: str = ""

    def revoked(self) -> bool:
        from app.core.security import session_active
        return grants.is_revoked(self.jti) or bool(self.session and not session_active(self.session))

    @property
    def owner(self) -> str:
        return owner_of(self.principal)


def owner_of(principal: dict[str, Any]) -> str:
    return str(principal.get("email") or principal.get("id") or "")


def _current(principal: dict[str, Any]) -> dict[str, Any]:
    """签发时权限是上界。后台、兼容工具和结果重读也必须核实现有身份。"""
    from app.core import users
    from app.core.security import ADMIN_ID
    from app.services.capabilities.invoke import resolve_user_id
    try:
        uid = resolve_user_id(principal)
    except InvokeError as exc:
        raise ServiceError(403, "无法核实账号，请重新登录") from exc
    if uid == ADMIN_ID and principal.get("role") == "admin":
        return {**principal, "id": uid}
    row = users.get_by_id(uid) if isinstance(uid, int) else None
    if not row or row["status"] != "active" or (principal.get("email") and principal["email"] != row["email"]):
        raise ServiceError(403, "账号无效或已停用，请核对授权")
    allowed = set(row.get("permissions") or [])
    return {**principal, "id": uid, "role": "user", "email": row["email"],
            "permissions": [k for k in principal.get("permissions") or [] if k in allowed]}


def _valid_access(ctx: BridgeContext, module: str) -> bool:
    if ctx.revoked() or not _can_access(module, ctx.principal):
        return False
    try:
        return _can_access(module, _current(ctx.principal))
    except ServiceError:
        return False


def result_owner(principal: dict[str, Any]) -> str:
    # 临时分页和长任务号分区。脱离了原授权的结果保留原文件，不再交给新授权。
    from app.services import warehouse
    from app.services.bi import ownership, warehouse as bi_store
    from app.services.data_gateway import state
    scopes = ownership.identities()
    return ownership.digest([principal.get("id"), principal.get("role"), owner_of(principal),
                             sorted(principal.get("permissions") or []), scopes, bi_store.result_scope(scopes),
                             state.result_scope(), warehouse.enabled(), warehouse.store.result_epoch()])


def bridge_context(token: str) -> BridgeContext:
    try:
        data = _serializer.loads(token, max_age=grants.TOKEN_MAX_AGE)
    except SignatureExpired as exc:
        raise ServiceError(status_code=401, detail="IvyeaAgent bridge token expired") from exc
    except BadSignature as exc:
        raise ServiceError(status_code=401, detail="IvyeaAgent bridge token invalid") from exc
    principal = data.get("principal") if isinstance(data, dict) else None
    if not isinstance(principal, dict) or not principal.get("role"):
        raise ServiceError(status_code=401, detail="IvyeaAgent bridge token missing principal")
    jti = str(data.get("jti") or "")
    from app.core.security import session_active
    session = str(data.get("session") or "")
    if ((jti and not jti.startswith("b2-")) or grants.is_revoked(jti)
            or (session and not session_active(session))):
        raise ServiceError(status_code=401, detail="这一轮已经结束，工具桥已收回")
    mode = str(data.get("mode") or "none")
    return BridgeContext(
        principal=_current({
            "id": principal.get("id"),
            "role": principal.get("role", "user"),
            "email": principal.get("email", ""),
            "permissions": list(principal.get("permissions") or []),
            "position": principal.get("position", ""),
        }),
        mode=mode if jti and mode in policy.MODES else "none", jti=jti, session=session)


def principal_from_token(token: str) -> dict[str, Any]:
    return bridge_context(token).principal


def activate_bridge(token: str) -> BridgeContext:
    from app.core.security import current_session, current_user
    ctx = bridge_context(token)
    if not ctx.jti:
        raise ServiceError(401, "请重新发起对话以取得当前授权")
    current_session.set(ctx.session)
    current_user.set(ctx.principal)
    return ctx


def activate_bridge_principal(token: str) -> dict[str, Any]:
    return activate_bridge(token).principal


def _can_access(module: str, principal: dict[str, Any] | None = None) -> bool:
    principal = principal or _principal()
    if principal.get("role") == "admin":
        return True
    if module in module_permissions.BASE_MODULES:
        return True
    # 页面对所有登录用户开放的板块（市场看板、ASIN 详情、收件箱…），工具也得开放。
    # 以前 home 不在任何一张授权表里，普通用户页面打得开、对话里却一个工具都没有。
    if table.BOARDS.get(module, ("", "", ""))[1] == "open":
        return True
    return module in (principal.get("permissions") or [])


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump())
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _limit(value: Any, max_chars: int = 24000) -> Any:
    """只做 JSON 化。**不再在这里截断** —— 截断统一由 results.shape 做，
    那里保证给出去的永远是合法结构，完整内容另存、可翻页。"""
    del max_chars
    return _jsonable(value)


def _obj(**props: Any) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": []}


def _str(desc: str = "", default: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string"}
    if desc:
        out["description"] = desc
    if default is not None:
        out["default"] = default
    return out


def _int(desc: str = "", default: int | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "integer"}
    if desc:
        out["description"] = desc
    if default is not None:
        out["default"] = default
    return out


def _num(desc: str = "", default: float | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "number"}
    if desc:
        out["description"] = desc
    if default is not None:
        out["default"] = default
    return out


def _arr(item: dict[str, Any], desc: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "array", "items": item}
    if desc:
        out["description"] = desc
    return out


async def _home_list_watch(args: dict[str, Any]) -> Any:
    from app.services.watchlist import asins
    return asins.list_watch()


async def _home_add_watch(args: dict[str, Any]) -> Any:
    from app.services.watchlist import asins
    return asins.add_watch(
        asin=str(args.get("asin") or "").strip().upper(),
        marketplace=str(args.get("marketplace") or "US").strip().upper(),
        kind=str(args.get("kind") or "competitor").strip(),
        label=str(args.get("label") or "").strip(),
    )


async def _home_pulse(args: dict[str, Any]) -> Any:
    from app.services.watchlist import asins
    return await asins.pulse(
        asin=str(args.get("asin") or "").strip().upper(),
        marketplace=str(args.get("marketplace") or "US").strip().upper(),
    )


async def _market_history(args: dict[str, Any]) -> Any:
    from app.services import market_research
    return market_research.list_history()


async def _market_collect(args: dict[str, Any]) -> Any:
    from app.services import market_research
    mode = str(args.get("mode") or "keyword").strip().lower()
    query = str(args.get("query") or "").strip()
    marketplace = str(args.get("marketplace") or "US").strip().upper()
    data_source = str(args.get("data_source") or "sorftime").strip().lower()
    if not query:
        raise ValueError("query is required")

    async def _progress(_step: str, _done: int, _total: int) -> None:
        return None

    service = market_research.pipeline_for(data_source)
    if mode == "asin":
        data, errors = await service.asin_pipeline(query, marketplace, _progress)
    else:
        mode = "keyword"
        data, errors = await service.keyword_pipeline(query, marketplace, _progress)
    return {"mode": mode, "query": query, "marketplace": marketplace,
            "data_source": data_source, "data_source_label": market_research.source_label(data_source),
            "data": _limit(data), "warnings": errors}


async def _market_generate_report(args: dict[str, Any]) -> Any:
    from app.services import market_research
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    mode = str(args.get("mode") or "keyword").strip().lower()
    marketplace = str(args.get("marketplace") or "US").strip().upper()
    data_source = str(args.get("data_source") or "sorftime").strip().lower()
    res = await market_research.generate_report(mode, query, marketplace, data_source)
    # 报告已落库（Sorftime 进统一报告任务 insight_jobs，其他源进市场调研历史）；正文截断，避免回灌爆上下文。
    return {"id": res["id"], "mode": res["mode"], "query": res["query"],
            "marketplace": res["marketplace"], "provider": res["provider"],
            "data_source": res["data_source"], "data_source_label": res["data_source_label"],
            "elapsed_s": res["elapsed_s"], "warnings": res.get("warnings") or [],
            "saved_to": res.get("saved_to") or "market_history", "verdict": res.get("verdict"),
            "report": _limit(res["report"], 12000)}


async def _playbook_history(args: dict[str, Any]) -> Any:
    from app.services import playbook_report
    return playbook_report.list_history()


async def _image_generate(args: dict[str, Any]) -> Any:
    """作图。**这是个长任务**：提交后返回 task_id，由 agent 自己轮询状态。

    为什么要把它做成工具：工作台已经有一条配好的作图链路（系统配置 → AI 生图），
    但它只挂在「AI 作图」那个页面上 —— 用户在任务台说"给我画一张主图"，
    agent 手里没有任何手段去调它，只能回一句"我做不到"。而这条链路本来就在
    这台机器上配好了。
    """
    from app.services import assistant_media

    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required")
    refs = [u for u in (args.get("image_urls") or []) if isinstance(u, str) and u.strip()]
    out = await assistant_media.submit_image(
        prompt,
        size=str(args.get("size") or "1024x1024"),
        n=max(1, min(int(args.get("n") or 1), 4)),
        image_urls=refs or None,
    )
    return {**out, "note": "已提交作图任务。用 image_status 查询进度，通常十几秒到一分钟。"}


async def _image_status(args: dict[str, Any]) -> Any:
    from app.services import assistant_media
    task_id = str(args.get("task_id") or "").strip()
    if not task_id:
        raise ValueError("task_id is required")
    return await assistant_media.image_status(task_id)


def _show_image(args: dict[str, Any]) -> Any:
    """把工作区里的一张图放进回答，让用户在网页上直接看见。

    图片本体**不进模型**（和用户贴图那条路一样）：ops 把文件复制进会话图库、换一个
    站内地址回给模型，模型只要把 `![](地址)` 写进正文，前端就渲染成图。
    """
    from app.services import assistant_media

    raw_path = str(args.get("path") or "").strip()
    if not raw_path:
        raise ValueError("path is required")
    roots = _show_image_roots()
    if not roots:
        raise ValueError(
            "还没有任何工作区绑定了目录，所以没有可以读图的地方。"
            "请在「任务台 → 工作区」给工作区绑一个目录（需要管理员），再试。")
    try:
        target = Path(raw_path).expanduser().resolve()
    except OSError as exc:
        raise ValueError(f"路径解不开：{exc}") from exc
    # resolve() 已经把符号链接展开了，所以这个包含判断连"软链接指到工作区外面"
    # 一起堵住 —— 只比字符串前缀的话，工作区里放一条指向 /etc 的软链就穿过去了。
    if not any(target == r or r in target.parents for r in roots):
        raise ValueError(
            f"{target} 不在任何已绑定的工作区目录里，不能展示。"
            f"当前允许：{'、'.join(str(r) for r in roots)}")
    if not target.is_file():
        raise ValueError(f"{target} 不是一个文件（或不存在）")
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise ValueError(f"读不了这个文件：{exc}") from exc
    url, size = assistant_media.store_session_image(data)     # 大小/魔数校验都在里面
    return {
        "url": url,
        "bytes": size,
        "caption": str(args.get("caption") or "").strip(),
        "note": f"图片已就绪。**把 `![{args.get('caption') or '图片'}]({url})` 原样写进你的回答正文**，"
                "用户才看得到它；只说「图在这里」是看不见的。地址会跟着会话存档留下来。",
    }


async def _playbook_generate_report(args: dict[str, Any]) -> Any:
    from app.services import playbook_report
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("query is required")
    res = await playbook_report.generate_report(
        str(args.get("mode") or "keyword").strip().lower(),
        query, str(args.get("marketplace") or "US").strip().upper(),
        str(args.get("price") or ""), str(args.get("cost") or ""),
        str(args.get("data_source") or "sorftime").strip().lower())
    return {"id": res["id"], "mode": res["mode"], "query": res["query"],
            "marketplace": res["marketplace"], "provider": res["provider"],
            "data_source": res["data_source"], "data_source_label": res["data_source_label"],
            "elapsed_s": res["elapsed_s"], "warnings": res.get("warnings") or [],
            "saved_to": res.get("saved_to") or "playbook_history", "verdict": res.get("verdict"),
            "report": _limit(res["report"], 12000)}


async def _asin_audit_start(args: dict[str, Any]) -> Any:
    from app.services import asin_audit
    return await asin_audit.start(
        asin=str(args.get("asin") or "").strip().upper(),
        marketplace=str(args.get("marketplace") or "US").strip().upper(),
        mode=str(args.get("mode") or "full").strip() or "full",
        runner=str(args.get("runner") or "auto").strip() or "auto",
    )


async def _asin_audit_list(args: dict[str, Any]) -> Any:
    from app.services import asin_audit
    return asin_audit.overview(int(args.get("limit") or 20))


async def _asin_audit_status(args: dict[str, Any]) -> Any:
    from app.services import asin_audit
    return asin_audit.status_of(str(args.get("job_id") or ""))


async def _ad_audit_list(args: dict[str, Any]) -> Any:
    from app.services import ad_audit
    return ad_audit.overview(int(args.get("limit") or 20))


async def _ad_audit_status(args: dict[str, Any]) -> Any:
    from app.services import ad_audit
    return ad_audit.status_of(str(args.get("job_id") or ""))


async def _ad_audit_start(args: dict[str, Any]) -> Any:
    from app.services import ad_audit
    return await ad_audit.start(
        job_id=str(args.get("job_id") or ""),
        goal=str(args.get("goal") or "profit"),
        output_mode=str(args.get("output_mode") or "report"),
        asin=str(args.get("asin") or "").strip().upper(),
        product_notes=str(args.get("product_notes") or ""),
        protected_keywords=list(args.get("protected_keywords") or []),
        runner=str(args.get("runner") or "auto"),
        daily_budgets=dict(args.get("daily_budgets") or {}),
    )


async def _listing_projects(args: dict[str, Any]) -> Any:
    from app.services.listing import projects
    return projects.list_projects()


async def _listing_create_project(args: dict[str, Any]) -> Any:
    from app.services.listing import projects
    asin = args.get("asin")
    if not isinstance(asin, str):
        raise InvokeError("请填写 ASIN 字符串", 422, "bad_arguments")
    try:
        return await projects.create_project(projects.CreateProjectReq(
            asin=asin,
            marketplace=str(args.get("marketplace") or "US").strip().upper(),
            supplier_url=str(args.get("supplier_url") or "") or None,
        ))
    except ServiceError as exc:
        if exc.status_code != 422:
            raise
        raise InvokeError(exc.detail, 422, "bad_arguments") from exc


async def _listing_get_project(args: dict[str, Any]) -> Any:
    from app.services.listing import projects
    return projects.get_project(str(args.get("project_id") or ""))


async def _listing_scrape(args: dict[str, Any]) -> Any:
    from app.services.listing import scrape
    return await scrape.scrape(str(args.get("project_id") or ""))


async def _listing_copy_jobs(args: dict[str, Any]) -> Any:
    from app.services.listing import copywriting
    return copywriting.list_copy_jobs()


async def _listing_create_copy_job(args: dict[str, Any]) -> Any:
    from app.services.listing import copywriting
    return await copywriting.create_copy_job(copywriting.CopyJobReq(
        marketplace=str(args.get("marketplace") or "US").strip().upper(),
        product_type=str(args.get("product_type") or "").strip(),
        asins=list(args.get("asins") or []),
        product_notes=str(args.get("product_notes") or ""),
        project_id=str(args.get("project_id") or "") or None,
    ))


async def _listing_start_copy_job(args: dict[str, Any]) -> Any:
    from app.services.listing import copywriting
    return await copywriting.start_copy_job(str(args.get("job_id") or ""))


async def _listing_get_copy_job(args: dict[str, Any]) -> Any:
    from app.services.listing import copywriting
    return copywriting.get_copy_job(str(args.get("job_id") or ""))


async def _deep_keyword(args: dict[str, Any]) -> Any:
    from app.services import deep_analysis
    keyword = str(args.get("keyword") or "")
    if not keyword:
        raise ValueError("keyword is required")
    return await deep_analysis.keyword_competition(
        keyword, str(args.get("country") or "US"), str(args.get("asin") or ""))


async def _deep_competitor(args: dict[str, Any]) -> Any:
    from app.services import deep_analysis
    asin = str(args.get("asin") or "")
    if not asin:
        raise ValueError("asin is required")
    return await deep_analysis.competitor_lookup(
        asin, str(args.get("country") or "US"),
        str(args.get("time_type") or "lately"), str(args.get("time_value") or "7"))


async def _deep_traffic(args: dict[str, Any]) -> Any:
    from app.services import deep_analysis
    asin = str(args.get("asin") or "")
    if not asin:
        raise ValueError("asin is required")
    return await deep_analysis.traffic_diagnosis(asin, str(args.get("country") or "US"))


async def _deep_history(args: dict[str, Any]) -> Any:
    from app.services import deep_analysis
    return deep_analysis.list_history()


async def _deep_generate_report(args: dict[str, Any]) -> Any:
    from app.services import deep_analysis
    tool = str(args.get("tool") or "").strip().lower()
    query = str(args.get("query") or args.get("asin") or args.get("keyword") or "").strip()
    if not query:
        raise ValueError("query (keyword or ASIN) is required")
    res = await deep_analysis.generate_report(tool, query, str(args.get("country") or "US").strip().upper())
    return {"id": res["id"], "tool": res["tool"], "title": res["title"], "query": res["query"],
            "country": res["country"], "elapsed_s": res["elapsed_s"],
            "saved_to": res.get("saved_to") or "deep_analysis_history", "verdict": res.get("verdict"),
            "report": _limit(res["report"], 12000)}


async def _monitor_snapshot(args: dict[str, Any]) -> Any:
    from app.services import system_monitor
    return system_monitor.snapshot()


async def _monitor_services(args: dict[str, Any]) -> Any:
    from app.services import system_monitor
    return system_monitor.list_services()


async def _monitor_token_usage(args: dict[str, Any]) -> Any:
    from app.services import token_report
    return token_report.summary()


async def _skill_tools_list(args: dict[str, Any]) -> Any:
    from app.services import skill_tools
    res = skill_tools.list_tools(
        q=str(args.get("query") or "") or None,
        category=str(args.get("category") or "") or None,
    )
    data = _jsonable(res)
    limit = max(1, int(args.get("limit") or 30))
    if isinstance(data, dict) and isinstance(data.get("tools"), list):
        data["total"] = len(data["tools"])
        data["tools"] = data["tools"][:limit]
    return data


async def _lingxing_status(args: dict[str, Any]) -> Any:
    from app.services import lingxing_console
    return await lingxing_console.status()


async def _lingxing_dashboard(args: dict[str, Any]) -> Any:
    from app.services.data_gateway import store_scope
    return _limit(await store_scope.board(args, "ads"))


async def _store_inventory(args: dict[str, Any]) -> Any:
    from app.services.data_gateway import store_scope
    return _limit(await store_scope.board(args, "inventory"))


async def _store_profit(args: dict[str, Any]) -> Any:
    from app.services.data_gateway import store_scope
    return _limit(await store_scope.board(args, "profit"))


async def _bi_query(args: dict[str, Any]) -> Any:
    from app.services.data_gateway import store_scope
    return _limit(store_scope.bi(args))


def _bi_parameters(*, diagnosis=False):
    """工具的枚举与日表查询共用，避免模型猜测日期维度、排序字段和币种。"""
    from app.services.bi import fx, query, values
    fields = {
        "source": {**_str("web 本机账号 / api 领星 API。省略跟随本人店铺来源，两套店铺独立"),
                   "enum": ["web", "api"]},
        "start": _str("本期首日 YYYY-MM-DD，含首尾，最多 366 天。省略默认近 30 天"),
        "end": _str("本期末日 YYYY-MM-DD，单日与 start 相同。省略默认截至昨日"),
        "sids": _str("逗号分隔的店铺编号字符串，网页为负、API 为正。未指定表示该来源全部授权店铺"),
        "currency": {**_str("仅在需要折算时指定目标币种，按 ECB 历史参考价折算，缺价不估算"),
                     "enum": list(fx.TARGETS)},
        "report_currency": {**_str("筛选原报表币种，不折算。与 currency 互斥"), "enum": list(values.CURRENCIES)},
    }
    if diagnosis:
        return _obj(**fields, top={**_int("各取几个拖累和拉动的 ASIN", default=8), "minimum": 1})
    return _obj(
        **fields,
        view={**_str("每日趋势用 overview 的 series。单品用 asin 和 q", default="overview"),
              "enum": ["overview", *sorted(query.DIMS)]},
        sort={**_str("明细排序字段", default="amount"), "enum": sorted(query.SORTABLE)},
        order={**_str("明细排序方向", default="desc"), "enum": ["asc", "desc"]},
        limit={**_int("明细每页行数", default=50), "minimum": 1, "maximum": 5000},
        offset={**_int("明细续查使用 next_offset，保持其余条件不变", default=0), "minimum": 0},
        q=_str("仅用于明细，搜索 ASIN 或标题"),
    )


_WAIT_S = 240  # 在代理的 300 秒超时前交回后台任务编号


async def _wait_insight(job_id: str) -> dict[str, Any]:
    import asyncio
    import time as _time
    from app.services.insight import jobs
    deadline = _time.monotonic() + _WAIT_S
    while True:
        job = jobs.get(job_id)
        # 本工具只允许续查关键词策略，不能借用户目录下其他任务的编号跨板块取报告。
        if (not job or job.get("kind") != "keyword_strategy"
                or "keyword_strategy" not in jobs.KINDS):
            raise ServiceError(404, "找不到任务，请核对原任务编号")
        if job.get("status") in ("done", "failed", "cancelled") or _time.monotonic() >= deadline:
            return job
        await asyncio.sleep(2)


async def _keyword_strategy(args: dict[str, Any]) -> Any:
    """关键词策略：启动（或续查）一份后台报告，最多等 4 分钟。

    用户问「该竞价哪些关键词」「帮我出一套广告关键词」「这个 ASIN 怎么建广告」时用。"""
    from app.services.insight import jobs, kinds
    kinds.load()
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        comps = args.get("competitors") or ""
        meta = jobs.create("keyword_strategy", {
            "mode": "asin" if str(args.get("mode") or "").lower() == "asin" or
                    len(str(args.get("query") or "").strip()) == 10 and str(args.get("query")).strip().upper().startswith("B0")
                    else "keyword",
            "query": str(args.get("query") or ""), "site": str(args.get("marketplace") or "US"),
            "competitors": comps, "price": args.get("price") or None,
            "target_acos": args.get("target_acos") or None, "sid": args.get("sid") or None,
        })
        job_id = meta["id"]
    job = await _wait_insight(job_id)
    status = job.get("status")
    out: dict[str, Any] = {"job_id": job_id, "status": status, "title": job.get("title"),
                           "page": "/keywords", "spent_points": job.get("spent")}
    if status == "done":
        res = job.get("result") or {}
        out.update(verdict=job.get("verdict"), facts=res.get("facts"),
                   report=_limit(job.get("report_md") or "", 14000),
                   note="完整分组、出价和广告批量表在「关键词策略」页，可导出 Excel。")
    elif status in ("failed", "cancelled"):
        out["error"] = job.get("error")
    else:
        out["steps"] = job.get("steps")
        out["note"] = f"还在后台跑。稍后用 job_id={job_id} 再调用本工具取结果，不要重新启动。"
    return out


async def _bi_margin_diagnosis(args: dict[str, Any]) -> Any:
    from app.services.data_gateway import store_scope
    return _limit(store_scope.bi(args, diagnosis=True))


async def _launch_check(args: dict[str, Any]) -> Any:
    """新品值不值得做：按选品 SOP（市场 / 竞争 / 需求 / 利润 / 风险五维 + 红线）评估一个品类，最多等 4 分钟。"""
    import asyncio
    import time as _time
    from app.services.insight import common as C, fetch
    from app.services.selection import engine, sop
    job_id = str(args.get("job_id") or "").strip()
    if not job_id:
        site = C.site(args.get("marketplace") or "US")
        keyword = C.keyword(args.get("keyword") or args.get("query"))
        node, name = str(args.get("node_id") or "").strip(), ""
        if not node:
            async with fetch.Session.open() as s:
                data, err = await s.call("category_search_from_product_name", {"product_name": keyword, "amz_site": site})
            rows = fetch.lst(data)
            if not rows:
                return {"error": f"Sorftime 没找到「{keyword}」对应的类目（{err or '空'}），换个更常见的产品名，或直接给 node_id"}
            node, name = fetch.text(rows[0].get("node_id")), fetch.text(rows[0].get("category_name"))
        profile = sop.merge_profile({
            "price": args.get("price") or None, "purchase_cny": args.get("purchase_cny") or None,
            "freight": args.get("freight") or None, "target_margin": args.get("target_margin") or None,
            # 专利检索一次 60 点：对话里默认不查，明确要了再查
            "patents": bool(args.get("patents")),
        })
        meta = engine.create(node_id=node, name=name or keyword, keyword=keyword, site=site, profile=profile)
        job_id = meta["id"]
    deadline = _time.monotonic() + _WAIT_S
    while True:
        job = engine.get(job_id)
        if job is None:
            raise ServiceError(404, "找不到任务，请核对原任务编号")
        if job.get("status") in ("done", "failed", "cancelled") or _time.monotonic() >= deadline:
            break
        await asyncio.sleep(2)
    status = job.get("status")
    out: dict[str, Any] = {"job_id": job_id, "status": status, "title": job.get("title"), "page": "/tools",
                           "spent_points": job.get("spent")}
    if status == "done":
        from app.services.selection.engine import _facts
        res = job.get("result") or {}
        out.update(facts=_facts(res) if res.get("score") else None, report=_limit(job.get("report_md") or "", 12000),
                   note="完整报告在「分析工具 → 选品分析」，可导出。")
    elif status in ("failed", "cancelled"):
        out["error"] = job.get("error")
    else:
        out["steps"] = job.get("steps")
        out["note"] = f"还在后台跑（选品评估约 30~90 点、几分钟）。稍后用 job_id={job_id} 再调用本工具取结果，不要重新启动。"
    return out


async def _lingxing_optimizer(args: dict[str, Any]) -> Any:
    """启动（或续查）一次领星规则引擎运行，就地等一会儿再返回。

    规则引擎是后台任务（POST 启动 → 轮询）。原来调的 lingxing.optimizer_run 已不存在。
    **等待上限 240 秒**：工具调用走 HTTP（/api/ivyea-agent/ops-tools/call），随包发的
    nginx 对 /api/ 的读超时是 300 秒，等得比它久，代理会先断开，agent 只拿到网络错误
    （冷启动跑 30 天窗口要逐日拉报表，可能超过 5 分钟）。没跑完就把运行 ID 交回去，
    agent 再次调用时带上 run_id 只续查同一次运行，不会重复启动。
    """
    import asyncio
    import time as _time
    from app.services import lingxing_console
    from app.services import lingxing_optimizer as lxopt
    run_id = str(args.get("run_id") or "").strip()
    if run_id:
        run = lxopt.get_opt_run(run_id)
        if not run:
            return {"error": f"找不到优化运行 {run_id}"}
    else:
        run = await lingxing_console.optimizer_run_start(
            sid=int(args.get("sid") or 0),
            days=int(args.get("days") or 0),
        )
    deadline = _time.monotonic() + 240
    while True:
        cur = lxopt.get_opt_run(run["id"]) or run
        if cur.get("status") in ("done", "failed"):
            return cur
        if _time.monotonic() >= deadline:
            break
        await asyncio.sleep(2)
    cur = dict(cur)
    cur["note"] = (f"规则引擎仍在后台运行（{cur.get('phase') or '进行中'}）。"
                   f"稍后用 run_id={cur['id']} 再调用本工具即可取结果，不要重新启动。")
    return cur


async def _lingxing_operate_tickets(args: dict[str, Any]) -> Any:
    from app.services import lingxing_console
    from app.services.data_gateway import store_scope, ad_tasks
    mode, rev, _ = store_scope.resolve(args)
    if rev:
        return {"source": mode, "items": ad_tasks.tasks(rev)["items"][:int(args.get("limit") or 50)]}
    return lingxing_console.list_tickets(int(args.get("limit") or 50))


async def _lingxing_operate_enable(args: dict[str, Any]) -> Any:
    from app.services import lingxing_console
    return await lingxing_console.operate_enable()


async def _lingxing_operate_disable(args: dict[str, Any]) -> Any:
    from app.services import lingxing_console
    return await lingxing_console.operate_disable()


async def _lingxing_datasets(args: dict[str, Any]) -> Any:
    from app.services import lingxing_console
    return lingxing_console.datasets()


async def _lingxing_read(args: dict[str, Any]) -> Any:
    """读任意领星数据集。

    补这个工具的原因：agent 原来只拿得到「大盘」和「规则引擎候选」两个**做好的结论**，
    取不到原始数据 —— 用户在任务台问一句"UK 站上周哪个词最费钱"，它连数都取不出来。
    数据集清单和每个数据集要哪些参数，用 lingxing_datasets 查。
    """
    from app.services import lingxing_console
    from app.services.lingxing_console import ReadRequest

    dataset = str(args.get("dataset") or "").strip()
    if not dataset:
        raise ValueError("dataset 必填；先用 lingxing_datasets 看有哪些数据集")
    params = args.get("params") or {}
    if isinstance(params, str):
        params = json.loads(params or "{}")
    return await lingxing_console.read(dataset, ReadRequest(params=params, force=bool(args.get("force"))))


_OPERATE_FIELDS = {"value": "new_value", "state": "new_state", "reason": "rationale"}


async def _lingxing_operate(args: dict[str, Any]) -> Any:
    """发起一次领星写操作。

    **它永远先建工单**，再按当前档位决定要不要当场执行：

      逐项确认档 → 建完就停，等人去「工单」页点确认
      自主执行档 → 立刻确认并执行；护栏、快照、审计、回滚一样不少

    也就是说这个工具不绕过任何一道闸 —— 它只是让 agent 能走完人走的那条路。
    """
    from app.core import hub_settings as _hs
    from app.services import lingxing_console
    from app.services.lingxing_console import ManualTicket
    from app.services import lingxing_operate as lxo

    # 接口的字段名和这个工具的参数名不一样。以前原样传过去，pydantic 把不认识的
    # value / state / reason 静默丢掉 —— 工单建出来了，新预算新竞价却一个都没带上。
    payload = {}
    for k, v in (args or {}).items():
        if v in (None, ""):
            continue
        key = _OPERATE_FIELDS.get(k, k)
        if key not in ManualTicket.model_fields:
            raise ValueError(f"没有这个参数：{k}")
        payload[key] = v
    ticket = await lingxing_console.operate_manual(ManualTicket(**payload))
    tid = (ticket or {}).get("id") or (ticket or {}).get("ticket_id")
    auto = not bool(_hs.get("lingxing_operate_require_human", True))
    if not (auto and tid):
        return {**(ticket or {}), "executed": False,
                "note": "工单已创建，等待人工确认。当前是「逐项确认」档；"
                        "要让我直接执行，请到「系统配置 → 领星」把执行档位切到「自主执行」。"}
    try:
        done = await lxo.confirm_ticket(str(tid), decided_by="agent")
        if not done or done.get("status") != "executed":
            return {**ticket, **(done or {}), "executed": False,
                    "status": (done or {}).get("status") or "uncertain", "note": HINTS["unknown"]}
        return {**done, "executed": True, "note": "已收到执行回执，可在工单页核对。"}
    except Exception as exc:  # noqa: BLE001
        current = lxo.get_ticket(str(tid)) or ticket
        return {**current, "executed": current.get("status") == "executed",
                "error": safe_detail(str(exc)), "note": HINTS["unknown"]}


TOOLS: tuple[OpsTool, ...] = (
    OpsTool("home_list_watch", "home", "Home 监控清单", "列出 Home 页已关注的 ASIN。", _obj(), _home_list_watch),
    OpsTool("home_add_watch", "home", "添加 ASIN 监控", "把一个 ASIN 添加到 Home 监控清单。", _obj(
        asin=_str("10 位 ASIN"), marketplace=_str(default="US"), kind=_str("competitor 或 own", "competitor"), label=_str("显示名"),
    ), _home_add_watch, destructive=True),
    OpsTool("home_pulse", "home", "刷新 ASIN 快照", "抓取一个 ASIN 的最新 Home 指标并写入快照。", _obj(
        asin=_str("10 位 ASIN"), marketplace=_str(default="US"),
    ), _home_pulse, destructive=True, long_running=True),
    OpsTool("market_history", "market", "市场调研历史", "读取市场调研板块历史报告。", _obj(), _market_history),
    OpsTool.typed("market_generate_report", "market", "生成市场调研报告",
                  "按关键词或 ASIN 从指定来源采集数据，调用 AI 合成报告并保存至市场调研历史。"
                  "只需要原始数据时请用 market_collect_data。",
                  ops_arguments.Market, _market_generate_report, long_running=True),
    OpsTool.typed("market_collect_data", "market", "市场数据采集",
                  "按关键词或 ASIN 从指定来源采集原始市场数据，不调用二次 AI 合成。",
                  ops_arguments.Market, _market_collect, long_running=True),
    OpsTool("playbook_history", "playbook", "打法历史", "读取打法/Launch Playbook 历史报告。", _obj(), _playbook_history),
    OpsTool.typed("image_generate", "tools", "AI 作图",
                  "提交生图任务，附参考图时改图。需要已配置的生图能力，可能消耗额度。"
                  "返回 task_id 后用 image_status 查结果，请勿重复提交。",
                  ops_arguments.ImageGenerate, _image_generate, long_running=True),
    OpsTool.typed("image_status", "tools", "作图任务状态",
                  "查询 image_generate 提交的任务，完成后返回图片地址。",
                  ops_arguments.ImageStatus, _image_status),
    OpsTool.typed("show_image", "tools", "给用户看图",
                  "把已绑定工作区内的图片复制到会话图库。请把返回的站内地址写成 ![说明](地址) 放入回答正文。"
                  "需要生成新图时请用 image_generate。",
                  ops_arguments.ShowImage, _show_image),
    OpsTool.typed("playbook_generate_report", "playbook", "生成打法推荐",
                  "按关键词或 ASIN 从指定来源采集数据，调用 AI 合成 Launch 方案并保存至打法推荐历史。",
                  ops_arguments.Playbook, _playbook_generate_report, long_running=True),
    OpsTool("asin_audit_start", "tools", "启动 ASIN 深度审计", "启动分析工具中的 ASIN 深度审计任务，返回 job_id。", _obj(
        asin=_str("10 位 ASIN"), marketplace=_str(default="US"), mode=_str("full 或 rewrite_only", "full"), runner=_str("auto/ivyea-agent/hermes/codex/claude", "auto"),
    ), _asin_audit_start, destructive=True, long_running=True),
    OpsTool("asin_audit_list", "tools", "ASIN 审计列表", "列出最近 ASIN 审计任务。", _obj(limit=_int(default=20)), _asin_audit_list),
    OpsTool("asin_audit_status", "tools", "ASIN 审计状态", "查询 ASIN 审计任务状态和结果。", _obj(job_id=_str("任务 ID")), _asin_audit_status),
    OpsTool("ad_audit_list", "tools", "广告审计列表", "列出最近广告报表审计任务。", _obj(limit=_int(default=20)), _ad_audit_list),
    OpsTool("ad_audit_status", "tools", "广告审计状态", "查询广告审计任务状态和结果。", _obj(job_id=_str("任务 ID")), _ad_audit_status),
    OpsTool("ad_audit_start", "tools", "启动广告审计", "对已上传的广告报表 job_id 启动审计。", _obj(
        job_id=_str("已上传报表任务 ID"), goal=_str("profit/new_launch/relaunch/clearance", "profit"),
        output_mode=_str("report 或 xlsx_plan", "report"), asin=_str("可选 ASIN"),
        product_notes=_str("产品说明"), protected_keywords=_arr(_str(), "保护词"), runner=_str(default="auto"),
        daily_budgets={"type": "object", "description": "source_id 到日预算的映射"},
    ), _ad_audit_start, destructive=True, long_running=True),
    OpsTool("listing_projects", "listing", "Listing 项目列表", "列出 Listing 工作台项目。", _obj(), _listing_projects),
    OpsTool("listing_create_project", "listing", "创建 Listing 项目", "按 ASIN 创建 Listing 工作台项目。", _obj(
        asin=_str("10 位 ASIN"), marketplace=_str(default="US"), supplier_url=_str("可选供应商链接"),
    ) | {"required": ["asin"]}, _listing_create_project, destructive=True),
    OpsTool("listing_get_project", "listing", "Listing 项目详情", "读取一个 Listing 项目详情。", _obj(project_id=_str("项目 ID")), _listing_get_project),
    OpsTool("listing_scrape", "listing", "采集 Listing 数据", "为 Listing 项目采集 Amazon 页面数据和主图。", _obj(project_id=_str("项目 ID")), _listing_scrape, destructive=True, long_running=True),
    OpsTool("listing_copy_jobs", "listing", "Listing 文案任务列表", "列出 Listing 批量文案任务。", _obj(), _listing_copy_jobs),
    OpsTool("listing_create_copy_job", "listing", "创建 Listing 文案任务", "创建文案生成任务，后续可启动并查询。", _obj(
        marketplace=_str(default="US"), product_type=_str("产品类型"), asins=_arr(_str(), "竞品 ASIN 列表"),
        product_notes=_str("产品说明"), project_id=_str("关联项目 ID"),
    ), _listing_create_copy_job, destructive=True),
    OpsTool("listing_start_copy_job", "listing", "启动 Listing 文案任务", "启动已创建的 Listing 文案任务。", _obj(job_id=_str("任务 ID")), _listing_start_copy_job, destructive=True, long_running=True),
    OpsTool("listing_get_copy_job", "listing", "Listing 文案任务状态", "查询 Listing 文案任务状态和结果。", _obj(job_id=_str("任务 ID")), _listing_get_copy_job),
    OpsTool("deep_keyword_competition", "tools", "关键词竞争分析", "调用深度分析工具箱的关键词竞争分析。", _obj(
        keyword=_str("关键词"), country=_str(default="US"), asin=_str("可选对标 ASIN"),
    ), _deep_keyword, long_running=True),
    OpsTool("deep_competitor_lookup", "tools", "竞品流量词反查", "调用深度分析工具箱反查 ASIN 关键词信号。", _obj(
        asin=_str("ASIN"), country=_str(default="US"), time_type=_str(default="lately"), time_value=_str(default="7"),
    ), _deep_competitor, long_running=True),
    OpsTool("deep_analysis_history", "tools", "分析工具历史", "读取分析工具板块的历史分析报告。", _obj(), _deep_history),
    OpsTool("deep_generate_report", "tools", "生成分析报告",
            "跑一项深度分析(关键词竞争/竞品反查/流量诊断/评论聚类/Listing 改写/产品定义)，程序取数计算、AI 解读，"
            "保存到「分析工具」板块历史。用户要做这类分析/出报告时用它。"
            "「规格级选品 / 这个品类该做什么规格、参数、功能、外观」用 spec(产品定义)。", _obj(
                tool=_str("keyword(关键词竞争) / competitor(竞品反查) / traffic(流量诊断) / reviews(评论聚类) / listing(Listing 改写)"
                          " / spec(产品定义：类目头部商品按参数分段算供给、销量、差评、外观，出规格级产品定义书，约 100 点)"),
                query=_str("关键词(keyword 时) 或 ASIN(其余；listing 可逗号分隔多个，最多 5 个)。"
                           "reviews：一个 ASIN=单品评论聚类；逗号分隔 2~5 个 ASIN=多品对比；品类词或类目 nodeId=类目 TOP8 痛点地图。"
                           "spec：品类词、类目 nodeId，或这个类目里的一个 ASIN"),
                country=_str("站点，如 US/UK", default="US")),
            _deep_generate_report, long_running=True),
    OpsTool("deep_traffic_diagnosis", "tools", "流量异动诊断", "调用深度分析工具箱诊断 ASIN 流量异常。", _obj(
        asin=_str("ASIN"), country=_str(default="US"),
    ), _deep_traffic, long_running=True),
    OpsTool("monitor_snapshot", "servmon", "服务器快照", "读取 CPU、内存、磁盘、网络快照。", _obj(), _monitor_snapshot),
    OpsTool("monitor_services", "servmon", "服务状态", "读取服务器监控中的 systemd 服务状态。", _obj(), _monitor_services),
    OpsTool("monitor_token_usage", "servmon", "Token 用量", "读取 Token 用量和模型成本概览。", _obj(), _monitor_token_usage),
    OpsTool("skill_tools_list", "skill-hub", "Skill 工具列表", "列出 Skill Tools 板块可运行工具。", _obj(query=_str("搜索词"), category=_str("分类"), limit=_int(default=30)), _skill_tools_list),
    OpsTool("lingxing_status", "lingxing", "领星状态", "读取领星集成开关和后端配置状态。", _obj(), _lingxing_status),
    OpsTool("bi_query", "lingxing", "经营分析查询 · 本机数据仓销售看板",
            "查本机经营历史优先用此工具，自动核对授权，无需传 revision。可查销售额、销量、广告花费、ACOS、TACOS、ROAS、"
            "退款率和退货率。start 和 end 是本期，自动对比紧邻等长上期。用 sids 限定店铺。单品使用 view=asin 及 q=商品ASIN。"
            "overview 给两期合计、每日趋势、店铺和涨跌贡献最大的 ASIN。asin、parent、store 明细有上期销量、订单毛利、"
            "结算毛利和退款率（_prev），用 next_query 续查。按报表币种分别读取。比率为总和÷总和，订单项未去重为独立订单。"
            "缺数、过期或币种不明的指标不可用于建议。", _bi_parameters(), _bi_query),
    OpsTool("bi_margin_diagnosis", "lingxing", "毛利率变化拆解",
            "回答「估算订单毛利率为什么降了（或涨了）」：用经营分析数据仓把本期与上一期（等长）的毛利率变化逐 ASIN 拆成"
            "「单品毛利率效应」和「结构效应」（两者相加正好等于总变化），列出拖累 / 拉动最多的 ASIN 和店铺，"
            "并给出同期 TACoS、退款率、促销折扣、订单项均额的变化。只读、不扣点。数字全部程序算，回答时直接引用。",
            _bi_parameters(diagnosis=True), _bi_margin_diagnosis),
    OpsTool("keyword_strategy", "playbook", "关键词策略",
            "回答「该竞价哪些关键词」「帮我出一套广告关键词」：给 ASIN 或种子词，自动判断市场定位（阶段 / 价格段），"
            "从 Sorftime 反查本品和竞品流量词、拓展词，加上已配的卖家精灵 / 自定义源（如 Helium 10）和店铺真实搜索词。店铺搜索词只列复核候选，不能直接认定本品成交或否词。"
            "程序分成精准核心 / 词组 / 广泛长尾 / 品牌防守 / 竞品品牌词 / 竞品 ASIN 定投，最多 150 个词 + 否定词 + 建议出价 + 广告批量表。"
            "约扣 6~12 点 Sorftime。最多等 4 分钟，没跑完返回 job_id，带上再调即可。",
            _obj(query=_str("ASIN 或种子关键词"), mode=_str("asin 或 keyword；不填按 query 自动判断"),
                 marketplace=_str("站点，如 US/UK/DE/JP", default="US"),
                 competitors=_str("竞品 ASIN，逗号分隔，最多 3 个；不填自动取首页月销最高的"),
                 price=_str("售价（站点币种），和 target_acos 一起填才会按利润压出价"),
                 target_acos=_str("目标 ACoS %"), sid=_int("店铺 SID：用近 7 天完整搜索词生成复核候选"),
                 job_id=_str("续查上一次没跑完的任务；填了就不再启动新任务")),
            _keyword_strategy, long_running=True),
    OpsTool("launch_check", "tools", "新品可行性评估",
            "回答「这个产品值不值得做 / 能不能上」：按选品 SOP 评估产品所在类目的市场、竞争、需求、利润、风险五维和红线，"
            "给出结论（建议做 / 谨慎 / 不建议）、总分、单件利润、三档月销下的月利润、首批资金和回本月数。"
            "约扣 30~90 点 Sorftime（专利检索另加 60 点，默认不查）。最多等 4 分钟，没跑完返回 job_id，带上再调即可。",
            _obj(keyword=_str("产品名 / 品类词，如 yoga mat"), marketplace=_str("站点", default="US"),
                 node_id=_str("已知类目 node_id 可直接给，跳过类目查找"),
                 price=_str("计划售价（站点币种），空=主流价格带中位价"), purchase_cny=_str("采购价（人民币/件），空=1688 同款中位价"),
                 freight=_str("头程（站点币/件）"), target_margin=_str("目标毛利率 %，默认 30"),
                 patents=_str("传 1 查专利（额外 60 点）"), job_id=_str("续查上一次没跑完的任务")),
            _launch_check, long_running=True),
    OpsTool("store_inventory", "lingxing", "店铺库存与补货", "读取所有店铺的 FBA 库存：断货 / 快断货 / 冗余 SKU 和补货量估算（日均 = 可售 ÷ 可售天数）。连不上领星时返回最近一次缓存并在 stale 里写明原因。", _obj(source=_str("web 本机账号 / api 领星 API。省略跟随本人店铺来源，两套店铺独立"), sids=_str("逗号分隔 SID，空=全部"), target_days=_int("补到能撑多少天", default=60), warn_days=_int("低于多少天算快断货", default=21)), _store_inventory, long_running=True),
    OpsTool("store_profit", "lingxing", "店铺 ASIN 利润", "读取近 1~7 天按 ASIN 的毛利、毛利率、TACoS（领星利润报表口径），金额按各店币种、不跨币种相加。", _obj(source=_str("web 本机账号 / api 领星 API。省略跟随本人店铺来源，两套店铺独立"), sids=_str("逗号分隔 SID，空=全部"), days=_int("1~7", default=7)), _store_profit, long_running=True),
    OpsTool("lingxing_dashboard", "lingxing", "领星广告大盘", "读取领星广告数据大盘。", _obj(source=_str("web 本机账号 / api 领星 API。省略跟随本人店铺来源，两套店铺独立"), sids=_str("逗号分隔 SID，空=全部"), days=_int(default=7)), _lingxing_dashboard, long_running=True),
    OpsTool("lingxing_optimizer", "lingxing", "领星规则优化候选", "运行领星店铺广告规则引擎，生成候选操作。最多等 4 分钟；没跑完会返回 run_id，带上它再调用即可取结果。", _obj(sid=_int("店铺 SID"), days=_int(default=0), run_id=_str("续查上一次未跑完的运行 ID；填了就不再启动新运行")), _lingxing_optimizer, long_running=True),
    OpsTool("lingxing_datasets", "lingxing", "领星数据集清单",
            "列出可读的领星数据集和每个数据集要哪些参数。**读数据前先看这个**。",
            _obj(), _lingxing_datasets),
    OpsTool("lingxing_read", "lingxing", "读领星数据",
            "按数据集读领星原始数据：广告活动 / 广告组 / 关键词 / 定向 / 各类报表 / "
            "搜索词报表 / FBA 库存 / ASIN 利润。仅用于原始数据集。本机经营数据仓、跨日销售和经营比率用 bi_query，先核实来源和店铺。", _obj(
                dataset=_str("数据集 key，如 sp_search_term_report"),
                params={"type": "object",
                        "description": '该数据集要求的参数，如 {"sid":1863,"report_date":"2026-08-15"}'},
                force=_str("传 1 跳过缓存直连领星")),
            _lingxing_read, long_running=True),
    OpsTool("lingxing_operate", "lingxing", "领星写操作",
            "改广告活动预算（campaign_budget）、启停、关键词竞价、定向竞价、广告组默认竞价、加词、否词。"
            "先建工单。「逐项确认」档等待人工确认，「自主执行」档可能直接修改广告。结果不明需核账，禁止重复提交。", _obj(
                op_type=_str("campaign_budget / keyword_bid / target_bid / adgroup_bid / "
                             "add_keyword / negate_keyword"),
                sid=_int("店铺 SID"),
                target_id=_str("要改的对象 ID（活动 / 关键词 / 定向 / 广告组）"),
                value=_num("新数值：预算或竞价"),
                state=_str("enabled / paused，改启停时用"),
                campaign_id=_str("加词 / 否词时的活动 ID"),
                ad_group_id=_str("加词 / 否词时的广告组 ID"),
                keyword_text=_str("要加的词 / 要否的词"),
                match_type=_str("匹配方式，如 EXACT / negativeExact"),
                reason=_str("为什么要改 —— 会写进审计")),
            _lingxing_operate, destructive=True, long_running=True),
    OpsTool("lingxing_operate_tickets", "lingxing", "领星操作工单", "列出领星操作工单。", _obj(source=_str("web 本机账号 / api 领星 API。省略跟随本人店铺来源，两套店铺独立"), limit=_int(default=50)), _lingxing_operate_tickets),
    OpsTool("lingxing_operate_enable", "lingxing", "开启领星操作开关", "开启领星可写态；实际写入仍需三重复核和人工确认。", _obj(), _lingxing_operate_enable, destructive=True),
    OpsTool("lingxing_operate_disable", "lingxing", "关闭领星操作开关", "关闭领星可写态，恢复只读。", _obj(), _lingxing_operate_disable, destructive=True),
)

_TOOL_BY_NAME = {tool.name: tool for tool in TOOLS}


def risk_of(name: str) -> str:
    """一个能力的风险级别。**认不出的一律当 R4**（不开放）。"""
    cap = registry.get(name)
    if cap is not None:
        return cap.risk
    if name in _TOOL_BY_NAME:
        return table.LEGACY_RISK.get(name, "R4")
    return "R4"


def _public_tool(tool: OpsTool) -> dict[str, Any]:
    risk = table.LEGACY_RISK.get(tool.name, "R4")
    board = table.BOARDS.get(tool.module, (tool.module, "", ""))
    return {
        "name": tool.name,
        "module": tool.module,
        "board": board[0],
        "title": tool.title,
        "description": tool.description,
        "parameters": tool.parameters,
        "risk": risk,
        "destructive": risk in ("R2", "R3"),
        "long_running": tool.long_running,
        "page": _CARD_PAGE.get(tool.name) or board[2],
    }


#: 有专门处理（就地等待、组合多步、写历史）的老工具：它们比裸接口好用，继续列出来，
#: 被它们覆盖的接口就不再重复列。其余老工具只是接口的薄包装，仍可按老名字调用，
#: 但目录里只列接口那一条，免得同一件事出现两次。
_KEEP_LISTED = frozenset({
    "market_generate_report", "market_collect_data", "playbook_generate_report",
    "deep_generate_report", "image_generate", "image_status", "show_image",
    "asin_audit_start", "asin_audit_status", "ad_audit_start", "ad_audit_status",
    "lingxing_optimizer", "lingxing_read", "lingxing_datasets", "lingxing_dashboard",
    "lingxing_operate", "lingxing_operate_tickets", "lingxing_operate_disable",
    "bi_query", "bi_margin_diagnosis", "keyword_strategy", "launch_check",
    "store_inventory", "store_profit", "deep_keyword_competition",
    "deep_competitor_lookup", "deep_traffic_diagnosis", "skill_tools_list",
})


def _catalog(principal: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """这个用户看得见的全部能力：(公开描述, 检索文本)。R4 不列。"""
    out: list[tuple[dict[str, Any], str]] = []
    caps = registry.capabilities()
    for tool in TOOLS:
        if table.LEGACY_RISK.get(tool.name, "R4") == "R4" or not _can_access(tool.module, principal):
            continue
        if caps and tool.name not in _KEEP_LISTED:
            continue
        row = _public_tool(tool)
        out.append((row, f"{tool.name} {tool.module} {row['board']} {tool.title} "
                         f"{tool.description}".lower()))
    for cap in caps.values():
        if cap.risk == "R4" or cap.legacy in _KEEP_LISTED:
            continue
        if not _can_access(cap.board, principal):
            continue
        out.append((cap.public(), cap.haystack))
    return out


def _module_matches(row, module):
    # 权限仍由 _catalog 按原始模块检查。模型可按界面板块或原模块发现已授权的只读工具。
    if not module or module in (row["module"], row.get("board")):
        return True
    name = row["name"]
    if name not in STORE_READS:
        return False
    board = _CARD_BOARD.get(name)
    if board and module in (board, table.BOARDS[board][0]):
        return True
    if module in ("领星广告", "广告分析", "广告大盘"):
        return name in ("bi_query", "lingxing_dashboard")
    if module in ("库存利润", "库存", "补货"):
        return name in ("store_inventory", "store_profit", "bi_query")
    return module in ("数据仓", "本机数据仓") and name in ("bi_query", "bi_margin_diagnosis")


def list_tools(module: str = "", query: str = "", principal: dict[str, Any] | None = None,
               limit: int = 0, brief: bool = False) -> dict[str, Any]:
    """能力目录。

    不带条件 = 全量；``query`` 按相关度排序；``brief`` 只给名字/标题/级别 —— 全量带
    参数结构有十几万字符，直接塞给模型等于把上下文占满。
    """
    principal = principal or _principal()
    module = (module or "").strip()
    q = (query or "").strip()
    hits: list[tuple[float, dict[str, Any]]] = []
    for row, hay in _catalog(principal):
        if not _module_matches(row, module):
            continue
        label = f"{row.get('board', '')} {row['title']} {row['name']}"
        if row["name"] == "bi_query":
            label += " 本机看板 领星 API warehouse 销售额 销量 对比 广告数据 广告效率 退款率 退货率 订单毛利 结算毛利 环比 ACOS TACOS ROAS CTR CPC CVR"
        sc = registry.score(q, label, hay)
        if q and sc <= 0:
            continue
        hits.append((sc, row))
    if q:
        hits.sort(key=lambda x: -x[0])
    total = len(hits)
    rows = [r for _, r in (hits[:limit] if limit and limit > 0 else hits)]
    if brief:
        rows = [{k: r[k] for k in ("name", "module", "board", "title", "risk") if k in r} for r in rows]
    return {
        "ok": True,
        "tools": rows,
        "total": total,
        "modules": sorted({row["module"] for row in rows}),
        "principal": {"role": principal.get("role"), "email": principal.get("email", "")},
    }


#: 审批卡上的参数名说人话。没列的照原名显示。
_PARAM_LABEL = {
    "mid": "来信", "text": "正文", "draft": "草稿", "asin": "ASIN", "marketplace": "站点", "kind": "类型",
    "label": "备注", "name": "名称", "cron": "时间", "prompt": "内容", "enabled": "启用", "mode": "档位",
    "sid": "店铺", "op_type": "操作", "target_id": "对象编号", "target_name": "对象", "value": "新值",
    "new_value": "新值", "cur_value": "当前值", "state": "新状态", "new_state": "新状态", "cur_state": "当前状态",
    "keyword": "关键词", "keyword_text": "关键词", "match_type": "匹配方式", "bid": "竞价", "reason": "理由",
    "rationale": "理由", "query": "查询", "project_id": "项目", "job_id": "任务", "task_id": "任务", "tid": "工单",
    "ids": "编号", "action": "动作", "dry_run": "只演练", "path": "路径", "content": "内容", "body": "内容",
    "url": "网址", "title": "标题", "category": "分类", "slug": "技能", "version": "版本", "repo": "仓库",
    "skill_name": "技能", "description": "说明", "folder_id": "文件夹", "data_source": "数据源", "step_id": "环节",
}


def _preview_lines(name: str, title: str, arguments: dict[str, Any]) -> list[str]:
    from app.core import secrets as _secrets
    desc = _describe(name)
    board = table.BOARDS.get(desc[1], ("",))[0] if desc else ""
    lines = [f"{board} · {title}" if board else title]
    for k, v in list((arguments or {}).items())[:20]:
        text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
        # 卡片按行切成可勾选的条目，正文里的换行会被拆散，所以换成可见的换行符
        text = text.replace("\r\n", "\n").replace("\n", " ⏎ ")
        shown = "***" if _secrets.is_secret_key(str(k)) else (text if len(text) <= 2000 else text[:2000] + "…")
        lines.append(f"- {_PARAM_LABEL.get(str(k), k)}: {shown}")
    return lines


def _describe(name: str) -> tuple[str, str, str] | None:
    """(标题, 板块 key, 页面)。找不到返回 None。"""
    cap = registry.get(name)
    if cap is not None:
        return cap.title, cap.board, cap.page
    tool = _TOOL_BY_NAME.get(name)
    if tool is not None:
        return tool.title, tool.module, _CARD_PAGE.get(name) or table.BOARDS.get(tool.module, ("", "", ""))[2]
    return None


def _missing(name: str) -> dict[str, Any]:
    import difflib
    names = [r["name"] for r in list_tools()["tools"]]
    near = difflib.get_close_matches(name, names, n=3, cutoff=0.6)
    words = name.replace("_", " ").replace(".", " ")
    near += [r["name"] for r in list_tools(query=words, limit=5)["tools"] if r["name"] not in near]
    return {"ok": False, "error": "tool_not_found", "tool": name,
            "detail": "没有这个能力，先用 ivyea_ops_list_tools 搜索。", "similar": near}


def prepare_call(name: str, arguments: dict[str, Any] | None, ctx: BridgeContext) -> dict[str, Any]:
    """调用之前问一句：这一步要不要审批。要的话发一张凭据，卡片内容也由这里出。"""
    name = (name or "").strip()
    desc = _describe(name)
    if desc is None:
        return _missing(name)
    title, board, page = desc
    if not _valid_access(ctx, board):
        return {"ok": False, "error": "permission_denied", "tool": name, "module": board,
                "detail": "你的账号没有这个板块的权限。"}
    risk = risk_of(name)
    verdict = policy.decide(risk, ctx.mode)
    if verdict == policy.DENY:
        out = {"ok": False, "error": "not_allowed", "tool": name, "risk": risk, "title": title,
               "detail": policy.deny_reason(risk, ctx.mode), "page": page}
        if page:
            out["note"] = f"把 `[去{table.BOARDS[board][0] if board in table.BOARDS else '页面'}]({page})` 写给用户。"
        return out
    out = {"ok": True, "tool": name, "title": title, "risk": risk, "decision": verdict}
    if verdict == policy.ASK:
        if grants.session_allowed(ctx.jti, name) and risk == "R2":
            out["decision"] = policy.ALLOW
        else:
            g = grants.create(ctx.jti, ctx.owner, name, arguments, risk)
            out.update(grant_id=g.id, preview="\n".join(_preview_lines(name, title, arguments or {})),
                       allow_session=risk == "R2")
    return out


STORE_READS = {"bi_query", "bi_margin_diagnosis", "lingxing_dashboard", "store_profit",
               "store_inventory", "lingxing_operate_tickets"}


async def _execute(name: str, args: dict[str, Any], principal: dict[str, Any],
                   summary_only: bool = False) -> dict[str, Any]:
    cap = registry.get(name)
    tool = _TOOL_BY_NAME.get(name)
    owner = result_owner(principal)
    try:
        if summary_only:
            from app.services.bi import local_summary
            if name not in local_summary.TOOLS or args.get("source") != "api":
                raise ServiceError(403, "仅可查看本机 API 经营汇总")
        if name in STORE_READS and tool is not None and cap is None:
            # 旧读工具没有统一的参数模型。不能把未识别的过滤条件丢掉后查询全部店铺。
            props = tool.parameters["properties"]
            invalid_text = any(args.get(k) is not None and not isinstance(args[k], str)
                               for k in ("source", "view", "q", "start", "end", "currency", "report_currency"))
            if name in ("bi_query", "bi_margin_diagnosis"):
                for key, value in args.items():
                    prop = props.get(key, {})
                    if (prop.get("type") == "integer"
                            and (type(value) is not int or value < prop.get("minimum", value)
                                 or value > prop.get("maximum", value))
                            or prop.get("type") == "string" and not isinstance(value, str)
                            or "enum" in prop and value not in prop["enum"]):
                        invalid_text = True
                        break
            if invalid_text or args.keys() - props.keys():
                raise ServiceError(422, "未执行查询，存在不支持的筛选参数或格式，请核对 " + "、".join(props))
        if name in STORE_READS and not args.get("source"):
            from app.services.data_gateway.store_scope import preferred
            args = {**args, "source": preferred(principal)}
        if name == "bi.status" and args.get("source") == "web" and args.get("revision", "") == "":
            # 任务台没有页面保存的版本号。与 bi_query 同样核对当前历史读权，再由真实接口复核。
            # 显式提供的版本号原样交给接口，过期或切换账号时不得重绑。
            from app.services.data_gateway.store_scope import resolve
            _, revision, _ = resolve({"source": "web"})
            args = {**args, "revision": revision}
        if cap is not None:
            result = await invoke(cap, args, principal)
            meta = {k: v for k, v in cap.public().items() if k not in ("parameters", "description")}
        else:
            if tool.argument_model:
                args = tool.argument_model.checked(args)
            result = tool.handler(args)
            if inspect.isawaitable(result):
                result = await result
            meta = {k: v for k, v in _public_tool(tool).items() if k not in ("parameters", "description")}
    except InvokeError as exc:
        return {"ok": False, "error": exc.code, "status_code": exc.status,
                "detail": safe_detail(_jsonable(exc.detail)), "tool": name}
    except Exception as exc:  # 单个执行器故障通过工具回执反馈
        write = name in ("image_generate", "lingxing_operate") or risk_of(name) in ("R2", "R3")
        code = exception_code(exc, write=write and not isinstance(exc, ValueError))
        if isinstance(exc, ServiceError):
            return {"ok": False, "error": code if code != "failed" else "http_error",
                    "status_code": exc.status_code, "detail": HINTS[code] if code == "unknown" else safe_detail(exc.detail),
                    "tool": name}
        logger.warning("能力执行失败 %s %s", name, type(exc).__name__)
        return {"ok": False, "error": code if code != "failed" else "tool_error",
                "detail": HINTS[code] if code == "unknown" else safe_detail(str(exc)), "tool": name}
    result = _jsonable(result)
    state = ops_state((cap.legacy if cap else "") or name, result)
    if summary_only:
        if state:
            return {"ok": False, "error": state, "detail": HINTS[state]}
        try:
            result = local_summary.project(name, result)
        except (KeyError, TypeError, ValueError, AttributeError):
            return {"ok": False, "error": "unknown", "detail": "无法确认汇总结构，已停止返回数据"}
    if state:
        result = clean_errors(result)
    try:
        shaped, more = results.shape(owner, result)
    except OSError as exc:
        logger.warning("结果存档失败 %s：%s", name, exc)
        shaped, more = _jsonable(result), {}
    if name in STORE_READS | {"bi.overview", "bi.table", "store.profit", "store.inventory", "ads.board"} and isinstance(result, dict) and isinstance(shaped, dict):
        # 先列范围与汇总，避免巡视的字数上限把币种、时间窗和完整性标志挤掉。
        header = {k: _jsonable(result[k]) for k in (
            "source", "source_warning", "quality", "metric_quality", "note", "missing_fields", "units", "stale", "basis", "start", "end", "window",
            "currency", "sids", "other_currency_coverage", "dim", "q", "prev_start", "prev_end", "prev_quality", "prev_complete_days",
            "prev_missing_dates", "prev_missing_fields", "comparison_note",
            "days", "requested_days", "complete_days", "missing_dates",
            "empty", "mixed_currency", "provisional", "summary", "totals", "prev_totals",
            "origin", "metric_note", "attribution_window", "offset", "next_offset", "total", "detail_note",
            "conversion", "other_currencies",
        ) if k in result}
        if more and isinstance(result.get("fx"), dict):
            fx = result["fx"]
            header["fx_summary"] = {k: fx[k] for k in ("target", "source", "sha256", "missing")}
            header["fx_summary"].update(count=len(fx["quotes"]), path="fx.quotes")
        if more:
            header["detail_note"] = "只显示部分明细，请按范围查询，勿据此推算合计。"
            if "next_offset" in header:
                # 查询本身分页后，模型上下文还可能再次裁切。只越过实际完整送达的行。
                shown = shaped.get("rows")
                if (more.get("path") == "rows" and shown and shown == result["rows"][:len(shown)]):
                    header["next_offset"] = header["offset"] + len(shown)
                    header["detail_note"] = "本页按大小截短，保持筛选条件，按 next_offset 续查。勿把本页当作全量。"
                else:
                    header["next_offset"] = None
                    header["detail_note"] = "本页未完整送达，分页暂停，请先读取存档或缩小范围。"
        if "preview" in shaped:
            if name in ("bi_query", "bi.overview") and "totals" in header:
                # 超过大小的经营概览保留两期准确合计，完整日表、店铺和异动仍可分页读。
                previous = result.get("prev")
                if previous:
                    header["prev"] = {k: _jsonable(previous[k]) for k in ("start", "end", "totals")}
                if result.get("movers"):
                    # 保留程序按完整集合计算的两侧贡献榜。每侧最多五项，完整明细仍可续读。
                    fields = ("sid", "asin", "amount", "amount_prev", "amount_delta", "volume", "volume_prev",
                              "predict_gross_profit", "predict_gross_profit_prev", "previous_only")
                    header["movers"] = {
                        side: [{k: r[k] for k in fields if k in r} for r in result["movers"][side][:5]]
                        for side in ("up", "down")
                    }
                    header["detail_note"] = "两期合计和涨跌榜来自完整查询。各榜最多五项，不能用榜单代替全部商品。"
                shaped = {}
            else:
                header["quality"] = "partial" if header.get("quality") == "complete" else header.get("quality", "partial")
                header.setdefault("note", "报表超过本次读取范围，请按店铺或日期缩小范围")
        shaped = {**header, **{k: v for k, v in shaped.items() if k not in header}}
    out = {"ok": state in ("", "pending", "submitted"), "tool": meta}
    if state:
        out.update(state=state, detail=HINTS[state])
        if not out["ok"]:
            out["error"] = state
    out["result"] = shaped
    if name == "bi_query" and isinstance(shaped, dict) and shaped.get("next_offset") is not None:
        out["next_query"] = {**args, "start": shaped["start"], "end": shaped["end"], "offset": shaped["next_offset"]}
        # 用户在续读间可能更改默认币种。下一页必须使用首份回执实际选中的原币种。
        if not args.get("currency") and shaped.get("currency"):
            out["next_query"]["report_currency"] = shaped["currency"]
    if more:
        if name in ("bi_query", "bi_margin_diagnosis") and more.get("result_id") and isinstance(result, dict):
            # 路径相对于存档根，不能带 result 前缀。仅列举确实存在的经营列表。
            paths = {}
            for key in ("series", "prev.series", "stores", "rows", "movers.up", "movers.down",
                        "fx.quotes", "drags", "lifts", "co_movements"):
                try:
                    section = results.resolve(result, key)
                except ValueError:
                    continue
                if isinstance(section, list):
                    paths[key] = len(section)
            more["paths"] = paths
        out["truncated"] = more
    if state or summary_only:
        return out
    try:
        card = cards.build(name, meta.get("title") or name, _CARD_BOARD.get(name) or meta.get("module") or "",
                           _CARD_PAGE.get(name) or meta.get("page") or "", _jsonable(result))
    except Exception:  # noqa: BLE001 —— 画不出卡片不能影响结果本身
        logger.warning("结果卡片生成失败 %s", name, exc_info=True)
        card = None
    if card:
        out["card"] = card
    return out


#: 老工具挂的模块是权限用的，和数据所属板块不是一回事
_CARD_BOARD = {"bi_query": "bi", "bi_margin_diagnosis": "bi", "store_inventory": "store_insights",
               "store_profit": "store_insights", "keyword_strategy": "playbook", "launch_check": "selection"}
_CARD_PAGE = {"bi_query": "/bi", "bi_margin_diagnosis": "/bi", "store_inventory": "/store", "store_profit": "/store",
              "keyword_strategy": "/keywords", "launch_check": "/tools"}


def _audit(name: str, risk: str, ctx_mode: str, principal: dict[str, Any], res: dict[str, Any]) -> None:
    if risk in ("R0",):
        return
    from app.core import audit
    audit.record("console", "call", target=name, outcome="ok" if res.get("ok") else "error",
                 detail={"risk": risk, "mode": ctx_mode, "state": res.get("state"),
                         "error": str(res.get("error") or "")[:200]},
                 actor_id=str(principal.get("id") or ""), actor_name=owner_of(principal))


async def call_tool(name: str, arguments: dict[str, Any] | None = None,
                    principal: dict[str, Any] | None = None, *,
                    ctx: BridgeContext | None = None, grant: str = "",
                    wait: float | None = None, summary_only: bool = False) -> dict[str, Any]:
    """执行一个能力。**权限在这里收口**，不管调用方（agent / 界面）声称什么。"""
    name = (name or "").strip()
    desc = _describe(name)
    if desc is None:
        return _missing(name)
    principal = ctx.principal if ctx else (principal or _principal())
    mode = ctx.mode if ctx else "user"
    if not _can_access(desc[1], principal):
        return {"ok": False, "error": "permission_denied", "tool": name, "module": desc[1]}
    args = arguments if isinstance(arguments, dict) else {}
    risk = risk_of(name)
    verdict = policy.decide(risk, mode)
    if verdict == policy.DENY:
        return {"ok": False, "error": "not_allowed", "tool": name, "risk": risk,
                "detail": policy.deny_reason(risk, mode), "page": desc[2]}
    if ctx and not _valid_access(ctx, desc[1]):
        return {"ok": False, "error": "permission_denied", "detail": HINTS["permission_denied"], "tool": name}
    if verdict == policy.ASK:
        allowed = risk == "R2" and grants.session_allowed(ctx.jti, name)
        if not allowed and not grants.consume(grant, ctx.jti, name, args):
            return {"ok": False, "error": "approval_required", "tool": name, "risk": risk,
                    "detail": "这一步要用户在审批卡上批准，且批准后参数不能再改。"
                              "如果界面没有弹卡，说明 IvyeaAgent 版本过旧，请先更新。"}

    try:
        owner = result_owner(_current(principal))
    except ServiceError:
        return {"ok": False, "error": "permission_denied", "tool": name, "detail": HINTS["permission_denied"]}

    async def _go() -> dict[str, Any]:
        from app.core.security import current_user
        try:
            active = _current(principal)
        except ServiceError:
            active = None
        if (not active or not _can_access(desc[1], active) or (ctx and ctx.revoked())
                or result_owner(active) != owner):
            return {"ok": False, "error": "permission_denied", "tool": name, "detail": HINTS["permission_denied"]}
        token = current_user.set(active)
        try:
            res = await _execute(name, args, active, summary_only)
            _audit(name, risk, mode, active, res)
            try:
                current = _current(active)
            except ServiceError:
                current = None
            denied = {"ok": False, "error": "permission_denied", "tool": name, "detail": "授权已变化，请核对操作回执"}
            if not current or not _can_access(desc[1], current) or (ctx and ctx.revoked()):
                return denied
            if result_owner(current) != owner:
                # 清理和开关操作本身会使旧结果失效。只允许返回固定格式的本次回执。
                receipt = {"data_sources.warehouse_clear": ("cleared", int),
                           "data_sources.warehouse_switch": ("enabled", bool)}.get(name)
                payload = res.get("result")
                if receipt and res.get("ok") and isinstance(payload, dict):
                    key, expected = receipt
                    if type(payload.get(key)) is expected:
                        return {"ok": True, "tool": res["tool"], "result": {key: payload[key]}}
                return denied
            return res
        finally:
            current_user.reset(token)

    return await tasks.run(owner, _go(), wait)
