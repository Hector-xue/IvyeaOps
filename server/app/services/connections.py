"""连接中心：系统配置首屏那几张「连接卡」的状态。

为什么单独有这一层
------------------
以前每个外部服务各报各的状态：领星在驾驶舱右上角、亚马逊和飞书在各自区块里、
模型要点「一键自检」才知道、数据源要逐个点「测试」。用户想知道「我这套东西现在
通不通」，得翻遍整页。这里把它们收成同一种形状：

    {id, name, state, summary, kind, kind_label, next, checked_at}

    state  ok        连上了
           error     配了但用不了 —— kind 说是哪一类错，next 说下一步做什么
           off       还没配
           unchecked 配了，但这次启动后还没检查过（后台正在查）

**什么时候真的去探测**：只在三种时候 —— 用户点「连接 / 检查」、保存配置后前端
紧跟一次检查、以及打开页面时发现上次结果已经超过一小时（后台补查，不挡这次请求）。
不在每次打开页面时打外部接口：领星的令牌桶是整个账号共享的，模型的真调用要花钱。

**浅查和深查**：自动补查（deep=False）只做不花钱、不占配额的检查 —— 本机
IvyeaAgent 的健康接口、领星换令牌（有缓存就用缓存）、MCP 的 tools/list、飞书换
tenant token。用户手动点的才深查：模型真回一句话、领星真读一次店铺列表、
亚马逊真打一次接口。

**失败分型**：所有探测的报错文本统一过 classify()，归到 KIND_LABEL 里的某一类。界面上不允许
出现只有「失败」两个字的结果 —— 那等于让用户自己去猜是密钥错了还是网络断了。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from app.core import hub_settings as _hs
from app.core.config import settings

logger = logging.getLogger("ivyea.services.connections")

# 顺序就是界面上卡片的顺序。
IDS: tuple[str, ...] = ("ai", "lingxing", "amazon", "market", "mail", "feishu")

NAMES: Dict[str, str] = {
    "ai": "AI 模型",
    "lingxing": "领星",
    "amazon": "亚马逊官方 API",
    "market": "市场数据",
    "mail": "邮箱",
    "feishu": "飞书",
}

# 没配的时候卡片上那一句：这张卡能带来什么。
PITCH: Dict[str, str] = {
    "ai": "全站 AI 都靠它：任务台、分析、写文案",
    "lingxing": "广告、利润、库存数据从这里来",
    "amazon": "库存、订单、广告的一手数据",
    "market": "Sorftime / SIF / 卖家精灵，做选品和调研",
    "mail": "买家来信自动分类、起草回复，24 小时内回",
    "feishu": "告警、巡检卡片、在飞书里点按钮审批",
}

STALE_S = 3600

KIND_LABEL: Dict[str, str] = {
    "auth": "凭证错误",
    "network": "网络不通",
    "permission": "权限不足",
    "quota": "余额不足",
    "ratelimit": "被限流",
    "model": "模型名不对",
    "other": "其他错误",
}


# ── 失败分型 ────────────────────────────────────────────────────────────────

_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 顺序有讲究：「余额不足」常以 402/403 出现，「IP 白名单」带着 auth 字样，
    # 都要排在笼统的「凭证错误」前面判。
    # 「模型名不对」最常见：厂商换了模型名、或者把 A 家的名字填进了 B 家。HTTP 400 / 404
    # 都有，报错里还常带 invalid 字样，必须排在「凭证错误」前面。
    ("model", ("not a valid model", "model not found", "model_not_found", "no such model",
               "does not exist", "unknown model", "invalid model", "模型不存在", "不支持的模型",
               "model_not_supported", "unsupported model")),
    ("quota", ("http 402", "402 ", "余额", "insufficient", "quota", "balance", "credit",
               "billing", "欠费", "额度")),
    ("ratelimit", ("http 429", "429 ", "rate limit", "ratelimit", "too many", "限流", "频繁",
                   "3001008")),
    ("permission", ("白名单", "whitelist", "ip not", "permission", "权限", "forbidden",
                    "scope", "not authorized", "99991672", "unauthorized_client")),
    ("auth", ("http 401", "401 ", "http 403", "403 ", "鉴权", "认证", "invalid", "incorrect",
              "密钥", "不合法", "2001013", "appsecret", "app_secret", "api key", "api_key",
              "token 不正确", "authentication", "unauthorized", "secret_invalid", "invalid_grant",
              "invalid_client", "10003", "10014", "app_id")),
    ("network", ("连接失败", "连接被拒绝", "超时", "timeout", "timed out", "connecterror",
                 "connection refused", "name or service", "getaddrinfo", "dns", "网络",
                 "unreachable", "urlopen error", "remote end closed", "ssl", "proxy",
                 "没连上", "未启动", "errno")),
)


_HTTP_CODE = re.compile(r"(?<!\d)(401|402|403|429)(?!\d)")
_BY_CODE = {"401": "auth", "402": "quota", "429": "ratelimit"}


def classify(text: str) -> str:
    low = (text or "").lower()
    # 有明确的 HTTP 状态码就先信状态码：我们自己的探针文案里常把几种可能并列写出来
    # （「鉴权失败 (HTTP 401)，检查密钥是否过期或额度耗尽」），光按关键词会被「额度」带偏。
    m = _HTTP_CODE.search(low)
    if m and m.group(1) in _BY_CODE:
        return _BY_CODE[m.group(1)]
    for kind, needles in _PATTERNS:
        if any(n in low for n in needles):
            return kind
    return "other"


# 每张卡 × 每类错误的下一步。认不出来就退到这张卡的通用建议。
_NEXT: Dict[str, Dict[str, str]] = {
    "ai": {
        "auth": "API Key 不对或已失效：到模型厂商控制台重新复制一个 Key 填进来。",
        "quota": "账户余额不足：到模型厂商控制台充值，或换一家有余额的。",
        "ratelimit": "被厂商限流了：稍等一会再试，或换一个并发更高的套餐。",
        "network": "连不上模型接口：国内服务器访问 OpenAI / Anthropic / Google 需要代理，"
                   "可以改用 DeepSeek、硅基流动这类国内直连的。",
        "permission": "这个 Key 没有调用该模型的权限：换一个模型，或到厂商控制台开通。",
        "model": "这家厂商没有这个模型名：点开 AI 模型卡，从模型下拉里重新挑一个（下拉列的是这个账号真能用的）。",
        "other": "点「管理」看完整报错；换个模型名试试。",
    },
    "lingxing": {
        "auth": "AppID / AppSecret 不对或已在领星后台被重置：到领星 ERP → 设置 → 开放接口核对后重新填。",
        "permission": "本机公网 IP 不在领星开放接口的白名单里：到领星 ERP → 设置 → 开放接口把它加进去。",
        "ratelimit": "领星接口限流：整个领星账号共用一个令牌桶，稍后会自动恢复。",
        "network": "连不上领星接口：多半是网络或领星服务暂时不可用，稍后会自动重试。",
        "quota": "领星账号的接口额度用完了：到领星后台查看开放接口配额。",
        "other": "点「管理」看完整报错。",
    },
    "amazon": {
        "auth": "LWA 凭据不对：核对开发者中心里应用的 Client ID / Secret，Refresh Token 需要重新授权获取。",
        "permission": "应用没有这个接口的角色权限：到开发者中心给应用加上对应角色，重新授权。",
        "network": "连不上：亚马逊凭据存在本机 IvyeaAgent 里，先确认它在运行；或服务器到亚马逊的网络不通。",
        "ratelimit": "亚马逊接口限流：稍后再试。",
        "quota": "亚马逊接口额度不足：稍后再试。",
        "other": "点「管理」看逐步检查结果。",
    },
    "market": {
        "auth": "Key 不对或已过期：到对应平台（sorftime.com / sif.com / sellersprite.com）的账户页重新复制。",
        "quota": "数据平台套餐到期或额度用完：到对应平台续费。",
        "ratelimit": "数据平台限流：稍后再试。",
        "network": "连不上数据平台：检查服务器能否访问对应域名。",
        "permission": "套餐没开通这个接口：到对应平台升级套餐。",
        "other": "点「管理」看是哪一家出的错。",
    },
    "mail": {
        "auth": "邮箱地址或授权码不对：授权码不是登录密码，要在邮箱「设置 → 客户端 / IMAP」里开启服务后单独生成。",
        "network": "连不上邮箱服务器：检查服务器能否访问对应的 imap / smtp 地址；企业邮箱可以在「高级」里手填服务器。",
        "permission": "邮箱没开 IMAP / SMTP 服务，或者开了安全登录：到邮箱「设置 → 客户端」里打开。",
        "ratelimit": "邮箱服务器限流：稍后会自动重试。",
        "quota": "邮箱空间或发信额度满了：到邮箱里清理或升级。",
        "other": "点「管理」看完整报错；微软邮箱（Outlook / Hotmail / 365）这一版还不支持。",
    },
    "feishu": {
        "auth": "App ID / App Secret 不对：到飞书开放平台 → 应用 → 凭证与基础信息重新复制。",
        "permission": "应用权限不够或改完权限没发布：开通 im:message 等权限后，记得「创建版本并发布」。",
        "network": "连不上飞书：国际版 Lark 要把域名切到 Lark。",
        "ratelimit": "飞书接口限流：稍后再试。",
        "quota": "飞书接口额度不足：稍后再试。",
        "other": "点「管理」看完整报错。",
    },
}


def next_step(cid: str, kind: str) -> str:
    table = _NEXT.get(cid, {})
    return table.get(kind) or table.get("other") or "点「管理」看完整报错。"


# ── 结果缓存（落盘：重启后不至于整排「未检查」）──────────────────────────────

_lock = threading.Lock()


def _state_path():
    return settings.data_dir / "connections_state.json"


def _load_state() -> Dict[str, Dict[str, Any]]:
    try:
        data = json.loads(_state_path().read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_result(cid: str, result: Dict[str, Any]) -> None:
    with _lock:
        state = _load_state()
        state[cid] = result
        try:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            p = _state_path()
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
            tmp.replace(p)
        except Exception:
            logger.debug("写连接状态缓存失败（不影响本次结果）", exc_info=True)


# 报错原文里可能带着 URL 查询串里的 key（Sorftime / 卖家精灵的 MCP 地址就是这样拼的）。
# 落盘、回给前端之前一律抹掉。
_SECRET_IN_TEXT = re.compile(r"((?:key|secret-key|secret|token|access_token|api_key)=)[^&\s'\"]+", re.I)


def _scrub(text: str) -> str:
    return _SECRET_IN_TEXT.sub(r"\1***", str(text or ""))[:400]


def _ok(summary: str, detail: str = "", **extra: Any) -> Dict[str, Any]:
    return {"ok": True, "summary": summary, "detail": _scrub(detail), "kind": "",
            "checked_at": time.time(), "extra": extra}


def _fail(cid: str, detail: str, kind: str = "", summary: str = "", **extra: Any) -> Dict[str, Any]:
    detail = _scrub(detail)
    kind = kind or classify(detail)
    return {"ok": False, "summary": summary or KIND_LABEL[kind], "detail": detail, "kind": kind,
            "next": next_step(cid, kind), "checked_at": time.time(), "extra": extra}


# ── 「配了没有」：只读本地配置，不出网 ────────────────────────────────────────

def configured(cid: str, cfg: Optional[Dict[str, Any]] = None) -> Optional[bool]:
    """True / False；None 表示光看本地配置判断不了（要问一下本机 IvyeaAgent）。"""
    cfg = cfg if cfg is not None else _hs.load()
    if cid == "lingxing":
        from app.services import lingxing_openapi
        return lingxing_openapi.is_configured()
    if cid == "mail":
        return bool(str(cfg.get("mail_address") or "").strip() and str(_hs.get("mail_password") or "").strip())
    if cid == "market":
        return any(str(_hs.get(k) or "").strip() for k in ("sorftime_key", "sif_key", "sellersprite_key"))
    if cid == "feishu":
        app = bool(str(cfg.get("alert_app_id") or "").strip() and str(_hs.get("alert_app_secret") or "").strip())
        if app or str(_hs.get("alert_webhook") or "").strip():
            return True
        # ops 这边空着不等于没配：飞书应用也可能只配在 IvyeaAgent 那边（巡检卡片、审批、
        # 飞书对话都读那一份）。要问一下 agent。
        return None
    # ai：模型可能是在 IvyeaAgent 那边（命令行 / 订阅登录）配的，ops 这边看不出来。
    # amazon：凭据只存在 IvyeaAgent 一侧。两者都要问 agent。
    return None


# ── 各连接的探测 ──────────────────────────────────────────────────────────────

async def _check_external_agent(agent_id: str, deep: bool) -> Dict[str, Any]:
    """全局智能体不是 IvyeaAgent 时，「AI」这张卡测的是它：装没装、登没登录，深查真让它回一句。"""
    from app.services.agent_backends import registry
    det = await asyncio.to_thread(lambda: registry.detect(agent_id, fresh=True))
    extra = {"agent": agent_id, "agent_label": det.label, "agent_model": det.model or "",
             "agent_version": det.version or ""}
    summary = " · ".join(x for x in (det.label, det.model or det.account or "") if x)
    if not det.installed:
        return _fail("ai", f"全局智能体 {det.label} 没装。{det.fix or ''}".strip(), kind="other", **extra)
    if not det.ready:
        return _fail("ai", f"{det.label}：{det.problem or '不可用'}。{det.fix or ''}".strip(), kind="auth", **extra)
    if not deep:
        return _ok(summary, "", **extra)
    from app.services import ai_synthesis_service as ai
    t0 = time.monotonic()
    try:
        text = await asyncio.wait_for(ai.generate_text_provider(agent_id, "只回复两个字：可用"), timeout=120.0)
    except asyncio.TimeoutError:
        return _fail("ai", f"{det.label} 120 秒没回话（超时）", kind="network", summary=summary, **extra)
    except Exception as exc:  # noqa: BLE001 —— 报错原文正是要给用户看的
        return _fail("ai", str(exc), **extra)
    if not (text or "").strip():
        return _fail("ai", f"{det.label} 回了空内容", kind="other", **extra)
    secs = time.monotonic() - t0
    return _ok(summary, f"回复正常，用时 {secs:.1f} 秒", **extra, latency_s=round(secs, 1))


async def _check_ai(deep: bool) -> Dict[str, Any]:
    from app.services.agent_backends import registry
    if registry.current_id() != "ivyea":
        return await _check_external_agent(registry.current_id(), deep)
    from app.services import ivyea_agent_service as agent
    avail = await asyncio.to_thread(agent.availability)
    if await asyncio.to_thread(agent.adopt_legacy_brain, avail):     # 老用户只配过全局兜底：刚把它补给主脑
        avail = await asyncio.to_thread(agent.availability)
    cfg = _hs.load()
    health = avail.get("health") if isinstance(avail.get("health"), dict) else {}
    model = (health or {}).get("model") or {}
    key_status = str(model.get("key_status") or "")
    agent_ready = bool(avail.get("available")) and bool(model.get("model")) and not key_status.startswith("missing")

    label = str(model.get("label") or model.get("provider") or "")
    name = str(model.get("model") or "")
    summary = " · ".join(x for x in (label, name) if x) if agent_ready else ""
    extra = {"agent_available": bool(avail.get("available")), "agent_ready": agent_ready,
             "agent_provider": str(model.get("provider") or ""), "agent_model": name}

    if not agent_ready:
        if not avail.get("available"):
            # agent 没起来：算「没配」还是「坏了」？
            # ops 侧有填过主脑的话，那就是坏了（服务没起来）；否则就是还没配。
            if str(cfg.get("ivyea_agent_provider") or cfg.get("ivyea_agent_api_key") or "").strip():
                return _fail("ai", f"IvyeaAgent 服务没启动：{avail.get('error') or ''}",
                             kind="network", **extra)
        return {"ok": None, "configured": False, "extra": extra, "checked_at": time.time()}

    # 主脑**最近一次真实调用**的结果。以前只看密钥在不在，于是服务商和模型名对不上、
    # 每次调用都 400 的状态，卡片上照样绿了一个多月。
    last = (health or {}).get("model_health") or {}
    if not deep and agent_ready and last.get("ok") is False:
        msg = str(last.get("error") or last.get("label") or "最近一次调用失败")
        kind = {"auth": "auth", "model": "model", "balance": "quota", "rate": "ratelimit", "forbidden": "permission",
                "network": "network"}.get(str(last.get("kind") or ""))
        return _fail("ai", msg, **({"kind": kind} if kind in KIND_LABEL else {}), summary=summary, **extra)
    if not deep:
        return _ok(summary, "", **extra)

    # 深查：真让模型回一句话。主脑优先 —— 全站 AI 默认就走它。
    from app.services import ai_synthesis_service as ai
    provider = "ivyea-agent" if agent_ready else "assistant"
    t0 = time.monotonic()
    try:
        text = await asyncio.wait_for(ai.generate_text_provider(provider, "只回复两个字：可用"), timeout=60.0)
    except asyncio.TimeoutError:
        return _fail("ai", "模型 60 秒没回话（超时）", kind="network", summary=summary, **extra)
    except Exception as exc:  # noqa: BLE001 —— 报错原文正是要给用户看的
        return _fail("ai", str(exc), **extra)
    if not (text or "").strip():
        return _fail("ai", "模型回了空内容", kind="other", **extra)
    secs = time.monotonic() - t0
    return _ok(summary, f"回复正常，用时 {secs:.1f} 秒", **extra, latency_s=round(secs, 1))


async def _check_lingxing(deep: bool) -> Dict[str, Any]:
    from app.services import lingxing_openapi as lo
    from app.services import lingxing_service as lx
    if not lo.is_configured():
        return {"ok": None, "configured": False, "checked_at": time.time(), "extra": {}}
    master = lx.is_master_enabled()
    prev = (_load_state().get("lingxing") or {}).get("extra") or {}
    if deep:
        try:
            res = await lx.openapi_verify(caller="connections")
        except Exception as exc:  # noqa: BLE001
            return _fail("lingxing", str(exc), master=master)
        code = str(res.get("probe_code") or "")
        if code not in ("0", "200", ""):
            return _fail("lingxing", f"读店铺列表失败 {code}：{res.get('probe_msg') or ''}", master=master)
        n = res.get("probe_seller_count")
        stores = n if isinstance(n, int) else prev.get("stores")
    else:
        st = await lo.check_connection()
        if st.get("ok") is False:
            return _fail("lingxing", str(st.get("error") or "换令牌失败"), master=master)
        stores = prev.get("stores")
    parts = ["已连接"]
    if isinstance(stores, int):
        parts.append(f"{stores} 个店铺")
    parts.append("只读" if master else "数据开关关着")
    return _ok(" · ".join(parts), "", stores=stores, master=master)


async def _check_amazon(deep: bool) -> Dict[str, Any]:
    from app.services import ivyea_agent_service as agent
    try:
        st = await asyncio.to_thread(agent.amazon_status)
    except Exception as exc:  # noqa: BLE001
        return _fail("amazon", f"IvyeaAgent 没连上：{exc}", kind="network")
    if st.get("ok") is False:
        return _fail("amazon", str(st.get("error") or "读取失败"))
    if not st.get("configured"):
        return {"ok": None, "configured": False, "checked_at": time.time(), "extra": {}}
    n = int(st.get("marketplace_count") or 0)
    ads = bool(st.get("ads_configured"))
    summary = " · ".join(x for x in ("已连接", f"{n} 个站点" if n else "还没加站点",
                                     "含广告" if ads else "") if x)
    extra = {"marketplaces": n, "ads": ads}
    if not deep:
        prev = _load_state().get("amazon") or {}
        if prev.get("ok") is False and prev.get("extra", {}).get("deep"):
            # 上次深查是失败的，浅查只能证明「填了」，不能证明「修好了」—— 别把红灯刷成绿灯。
            return {**prev, "checked_at": time.time()}
        return _ok(summary, "", **extra)
    try:
        r = await asyncio.to_thread(agent.amazon_action, {"action": "verify"})
    except Exception as exc:  # noqa: BLE001
        return _fail("amazon", str(exc), deep=True, **extra)
    steps = r.get("steps") or []
    bad = next((s for s in steps if not s.get("ok")), None)
    if not r.get("ok") or bad:
        text = f"{bad.get('step')}：{bad.get('detail') or ''} {bad.get('hint') or ''}" if bad else str(r.get("error") or "检查未通过")
        return _fail("amazon", text, deep=True, steps=steps, **extra)
    return _ok(summary, "；".join(f"{s.get('step')} ✓" for s in steps)[:300], deep=True, steps=steps, **extra)


_MARKET_LABEL = {"sorftime_key": "Sorftime", "sif_key": "SIF", "sellersprite_key": "卖家精灵"}


async def _check_market(deep: bool) -> Dict[str, Any]:
    from app.services import settings_test
    keys = [k for k in _MARKET_LABEL if str(_hs.get(k) or "").strip()]
    if not keys:
        return {"ok": None, "configured": False, "checked_at": time.time(), "extra": {}}
    probes = {"sorftime_key": settings_test._probe_sorftime, "sif_key": settings_test._probe_sif,
              "sellersprite_key": settings_test._probe_sellersprite}
    results = await asyncio.gather(*[probes[k](str(_hs.get(k) or "").strip()) for k in keys],
                                   return_exceptions=True)
    sources: List[Dict[str, Any]] = []
    for k, r in zip(keys, results):
        if isinstance(r, BaseException):
            r = {"ok": False, "detail": str(r)}
        detail = _scrub(r.get("detail") or "")
        item = {"key": k, "label": _MARKET_LABEL[k], "ok": bool(r.get("ok")), "detail": detail}
        if not item["ok"]:
            item["kind"] = classify(detail)
            item["kind_label"] = KIND_LABEL[item["kind"]]
        sources.append(item)
    good = [s["label"] for s in sources if s["ok"]]
    bad = [s for s in sources if not s["ok"]]
    if bad and not good:
        first = bad[0]
        return _fail("market", f"{first['label']}：{first['detail']}", kind=first["kind"], sources=sources)
    summary = " · ".join(good)
    detail = "；".join(f"{s['label']} {s['kind_label']}" for s in bad)
    # 部分可用算「连上了」：有一家能用，选品调研就能跑。坏掉的那家写进 detail。
    return _ok(summary, detail, sources=sources)


async def _check_feishu(deep: bool) -> Dict[str, Any]:
    import httpx
    cfg = _hs.load()
    app_id = str(cfg.get("alert_app_id") or "").strip()
    secret = str(_hs.get("alert_app_secret") or "").strip()
    webhook = str(_hs.get("alert_webhook") or "").strip()
    if not (app_id and secret):
        if webhook:
            # 只有群机器人：能发文本，永远点不了按钮。不去真发消息（每小时一条会被骂）。
            return _ok("仅群机器人 · 不能点按钮", "只配了 Webhook，卡片和审批按钮用不了；要用就补上应用凭据。",
                       webhook_only=True)
        # 应用凭据只在 IvyeaAgent 那边：巡检卡片 / 审批 / 对话照常工作，但服务器 CPU 告警是
        # 独立的看门狗、只读这边这一份（agent 挂了它还要能报警）—— 算连上了，但要说出来。
        from app.services import ivyea_agent_service as agent
        try:
            st = await asyncio.to_thread(agent.feishu_status, False)
        except Exception:  # noqa: BLE001 —— agent 不在：就当没配
            st = {}
        if ((st or {}).get("app") or {}).get("configured"):
            return _ok("已连接 · 服务器告警没配",
                       "飞书应用只配在 IvyeaAgent 那边：巡检卡片、审批、飞书对话正常；"
                       "服务器 CPU 告警读的是这边，点开把同一个应用填进来。", agent_only=True)
        return {"ok": None, "configured": False, "checked_at": time.time(), "extra": {}}
    host = "https://open.larksuite.com" if str(cfg.get("alert_feishu_domain") or "") == "lark" \
        else "https://open.feishu.cn"
    try:
        async with httpx.AsyncClient(timeout=15.0) as c:
            r = await c.post(f"{host}/open-apis/auth/v3/tenant_access_token/internal",
                             json={"app_id": app_id, "app_secret": secret})
        data = r.json() if r.status_code == 200 else {}
    except Exception as exc:  # noqa: BLE001
        return _fail("feishu", f"{type(exc).__name__}: {exc}", kind="network")
    if r.status_code != 200:
        return _fail("feishu", f"HTTP {r.status_code}")
    if data.get("code") != 0:
        return _fail("feishu", f"飞书拒绝：code={data.get('code')} {data.get('msg') or ''}")
    chat = bool(str(cfg.get("alert_chat_id") or "").strip())
    return _ok("已连接" + ("" if chat else " · 还没选群"), "", chat=chat)


async def _check_mail(deep: bool) -> Dict[str, Any]:
    from app.services import mail_service as mail
    cfg = mail._cfg()  # noqa: SLF001 —— 同一份「读配置 + 解密授权码」
    if not mail.is_configured(cfg):
        return {"ok": None, "configured": False, "checked_at": time.time(), "extra": {}}
    try:
        res = await asyncio.to_thread(mail.probe, cfg, deep)
    except Exception as exc:  # noqa: BLE001
        return _fail("mail", str(exc))
    st = mail.stats(days=7)
    parts = [str(cfg.get("mail_address") or "")]
    if not cfg.get("mail_enabled"):
        parts.append("收信没开")
    elif st["open"]:
        parts.append(f"{st['open']} 封待回复")
    detail = ""
    if deep and res.get("amazon_30d") is not None:
        detail = f"近 30 天亚马逊来信 {res['amazon_30d']} 封"
    err = mail.last_error()
    if err.get("text"):
        # 登录能过、但上一轮收信失败了（比如搜索命令被拒）—— 别报绿灯
        return _fail("mail", f"上一轮收信失败：{err['text']}")
    return _ok(" · ".join(p for p in parts if p), detail, enabled=bool(cfg.get("mail_enabled")))


_CHECKERS = {"ai": _check_ai, "lingxing": _check_lingxing, "amazon": _check_amazon,
             "market": _check_market, "mail": _check_mail, "feishu": _check_feishu}


# ── 对外 ──────────────────────────────────────────────────────────────────────

def _view(cid: str, cached: Dict[str, Any], is_configured: Optional[bool]) -> Dict[str, Any]:
    base = {"id": cid, "name": NAMES[cid], "pitch": PITCH[cid]}
    if is_configured is False or (cached.get("configured") is False and is_configured is None):
        return {**base, "state": "off", "summary": "", "detail": "", "kind": "", "kind_label": "",
                "next": "", "checked_at": cached.get("checked_at") or 0}
    ok = cached.get("ok")
    if ok is None:
        return {**base, "state": "unchecked", "summary": "", "detail": "", "kind": "", "kind_label": "",
                "next": "", "checked_at": 0}
    kind = cached.get("kind") or ""
    view = {**base, "state": "ok" if ok else "error", "summary": cached.get("summary") or "",
            "detail": cached.get("detail") or "", "kind": kind,
            "kind_label": KIND_LABEL.get(kind, "") if kind else "",
            "next": cached.get("next") or "", "checked_at": cached.get("checked_at") or 0}
    extra = cached.get("extra") or {}
    if cid == "market" and extra.get("sources"):
        view["sources"] = extra["sources"]
    if cid == "market":
        # 连得上不等于接口没变：数据源健康查出来的「接口变了」也挂在这张卡上（只读本地文件）
        try:
            from app.services import source_health
            view["health_problems"] = len(source_health.status("sorftime").get("problems") or [])
        except Exception:   # noqa: BLE001
            view["health_problems"] = 0
    if cid == "amazon" and extra.get("steps"):
        view["steps"] = extra["steps"]
    return view


def snapshot() -> Dict[str, Any]:
    """只读缓存和本地配置，不出网。返回卡片列表 + 哪些该在后台补查。"""
    cfg = _hs.load()
    state = _load_state()
    now = time.time()
    items: List[Dict[str, Any]] = []
    stale: List[str] = []
    for cid in IDS:
        is_conf = configured(cid, cfg)
        cached = dict(state.get(cid) or {})
        if cid == "lingxing" and is_conf:
            # 领星的连接结果有一份「活的」：每次真去换令牌都会记。比缓存新就用它。
            from app.services import lingxing_openapi as lo
            live = lo.connection_state()
            if live.get("ok") is not None and float(live.get("checked_at") or 0) > float(cached.get("checked_at") or 0):
                if live["ok"]:
                    if cached.get("ok") is not True:
                        cached = {"ok": True, "summary": "已连接", "extra": cached.get("extra") or {}}
                    cached["checked_at"] = live["checked_at"]
                else:
                    cached = _fail("lingxing", str(live.get("error") or ""))
                    cached["checked_at"] = live["checked_at"]
        view = _view(cid, cached, is_conf)
        items.append(view)
        if is_conf is False:
            continue
        if view["state"] == "unchecked" or now - float(view.get("checked_at") or 0) > STALE_S:
            stale.append(cid)
    return {"items": items, "stale": stale}


async def check(cid: str, deep: bool = False) -> Dict[str, Any]:
    if cid not in _CHECKERS:
        raise KeyError(cid)
    try:
        result = await _CHECKERS[cid](deep)
    except Exception as exc:  # noqa: BLE001 —— 探测本身炸了也要给出能看懂的结果
        logger.warning("连接检查 %s 异常", cid, exc_info=True)
        result = _fail(cid, f"{type(exc).__name__}: {exc}")
    _save_result(cid, result)
    return _view(cid, result, configured(cid))


# 不用 asyncio.Lock：模块级创建的锁在 py3.9 上会绑死到导入时的事件循环，测试里换个
# 循环就报 "attached to a different loop"。这里只在事件循环线程里读写，集合操作之间
# 没有 await，天然不会交错。
_bg_running: set[str] = set()
_bg_tasks: set = set()


def start_background_refresh(ids: Iterable[str]) -> List[str]:
    """浅查一批（打开页面时发现过期才调），不等结果。同一张卡同时只查一次。

    「登记为正在查」必须在建任务**之前**同步做完：任务要等下一轮事件循环才开始跑，
    这中间再来一个请求，看到的 _bg_running 还是空的，就会把同一批再查一遍。
    必须在事件循环里调用（路由函数里）。
    """
    todo = [c for c in ids if c in _CHECKERS and c not in _bg_running]
    if not todo:
        return []
    _bg_running.update(todo)

    async def _run() -> None:
        try:
            await asyncio.gather(*[check(c, deep=False) for c in todo], return_exceptions=True)
        finally:
            _bg_running.difference_update(todo)

    task = asyncio.get_running_loop().create_task(_run())
    _bg_tasks.add(task)              # 留住引用，否则任务可能在跑完前被回收
    task.add_done_callback(_bg_tasks.discard)
    return todo


def checking() -> List[str]:
    return sorted(_bg_running)
