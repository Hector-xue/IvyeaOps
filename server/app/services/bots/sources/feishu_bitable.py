"""飞书多维表格当任务来源：「状态」列是「待办」的行 → 工作单；建好改「处理中」，做完改「已完成」并把结果写进「结果」列。

用 ops 这边配的飞书应用（系统配置 → 通知里的 App ID / Secret）换 tenant_access_token；应用要被加进那张多维表格
（文档右上角「…」→「添加文档应用」）才读得到。HTTP 调用收在 :func:`_call`，测试替换它。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
import time
from typing import Any, Optional

from .base import Field, Item, SourceError

_token: dict[str, Any] = {"value": "", "exp": 0.0, "app": ""}


def _creds() -> tuple[str, str, str]:
    from app.core import hub_settings
    cfg = hub_settings.load()
    app_id = str(cfg.get("alert_app_id") or "").strip()
    secret = str(hub_settings.get("alert_app_secret") or "").strip()
    host = "https://open.larksuite.com" if str(cfg.get("alert_feishu_domain") or "") == "lark" else "https://open.feishu.cn"
    if not (app_id and secret):
        raise SourceError("ops 这边没配飞书应用：系统配置 → 通知 里填 App ID 和 App Secret（和 IvyeaAgent 用同一个应用就行）")
    return app_id, secret, host


async def _call(method: str, url: str, *, json: Optional[dict] = None, token: str = "") -> dict[str, Any]:
    import httpx
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=20.0) as c:
            r = await c.request(method, url, json=json, headers=headers)
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"连不上飞书：{type(exc).__name__}") from exc
    try:
        data = r.json()
    except ValueError as exc:
        raise SourceError(f"飞书返回的不是 JSON（HTTP {r.status_code}）") from exc
    if data.get("code") not in (0, None):
        msg = str(data.get("msg") or "")
        hint = "（应用没被加进这张多维表格？文档右上角「…」→「添加文档应用」）" if data.get("code") in (91402, 91403, 1254302) else ""
        raise SourceError(f"飞书拒绝：{data.get('code')} {msg}{hint}")
    return data


async def _tenant_token() -> tuple[str, str]:
    app_id, secret, host = _creds()
    if _token["value"] and _token["app"] == app_id and _token["exp"] > time.time() + 60:
        return _token["value"], host
    data = await _call("POST", f"{host}/open-apis/auth/v3/tenant_access_token/internal",
                       json={"app_id": app_id, "app_secret": secret})
    _token.update(value=data.get("tenant_access_token") or "", exp=time.time() + int(data.get("expire") or 3600), app=app_id)
    if not _token["value"]:
        raise SourceError("飞书没给 tenant_access_token")
    return _token["value"], host


def text_of(v: Any) -> str:
    """多维表格单元格 → 纯文本（文本列是 [{text}] 段落，人员列是 [{name}]，单选是字符串）。纯函数。"""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return str(v.get("text") or v.get("name") or v.get("link") or "")
    if isinstance(v, list):
        return "".join(text_of(x) for x in v)
    return str(v)


_URL = re.compile(r"/base/([A-Za-z0-9]+)(?:\?.*?table=([A-Za-z0-9]+))?")

_OPS_FIELDS = {"site_field": "站点", "shop_field": "店铺", "asin_field": "ASIN", "request_field": "需求类型",
               "owner_field": "负责人", "due_field": "截止时间", "reference_field": "参考图"}


def _context(fields, cfg):
    lines = []
    for key, label in _OPS_FIELDS.items():
        raw = fields.get(cfg.get(key)) if cfg.get(key) else None
        value = text_of(raw).strip()
        if key == "due_field" and value.isdigit() and len(value) == 13:
            due = datetime.fromtimestamp(int(value) / 1000, timezone(timedelta(hours=8)))
            value = due.strftime("%Y-%m-%d %H:%M") + " 北京时间"
        if key == "reference_field":
            links = []
            for part in raw if isinstance(raw, list) else [raw]:
                if isinstance(part, dict) and part.get("file_token"):
                    links.append(f"飞书附件 {part.get('name') or '图片'}（在原表查看）")
                else:
                    text = part.get("link") if isinstance(part, dict) and part.get("link") else text_of(part)
                    if str(text).strip():
                        links.append(str(text).strip())
            value = "、".join(links)
        if value:
            lines.append(f"{label} · {value[:800]}")
    return lines


class BitableAdapter:
    kind = "bitable"
    label = "飞书多维表格"
    fields = [
        Field("url", "多维表格链接", required=True, hint="浏览器地址栏里那个（带 table= 的）"),
        Field("title_field", "标题列", "标题"),
        Field("body_field", "描述列", "描述"),
        Field("status_field", "状态列", "状态"),
        Field("todo_value", "状态是这个才接", "待办"),
        Field("doing_value", "接了改成", "处理中"),
        Field("done_value", "做完改成", "已完成"),
        Field("result_field", "结果写进这一列", "结果"),
        Field("author_field", "提出人列（可空）", ""),
        *(Field(k, f"{label}列", label, hint="没有这列可以留空") for k, label in _OPS_FIELDS.items()),
    ]

    def check(self, cfg: dict[str, Any]) -> dict[str, Any]:
        url = str(cfg.get("url") or "").strip()
        m = _URL.search(url)
        app_token = str(cfg.get("app_token") or (m.group(1) if m else "")).strip()
        table = str(cfg.get("table_id") or (m.group(2) if m and m.group(2) else "")).strip()
        if not all(re.fullmatch(r"[A-Za-z0-9_-]+", token) for token in (app_token, table)):
            raise SourceError("贴多维表格的链接（地址栏里带 /base/… 和 table=… 的那个）")
        out = {"url": url, "app_token": app_token, "table_id": table}
        for f in self.fields[1:]:
            out[f.key] = str(cfg.get(f.key) if cfg.get(f.key) is not None else f.default).strip()[:60]
        for k in ("title_field", "status_field", "todo_value"):
            if not out[k]:
                raise SourceError("标题列、状态列、「状态是这个才接」不能空")
        return out

    def _base(self, host: str, cfg: dict[str, Any]) -> str:
        return f"{host}/open-apis/bitable/v1/apps/{cfg['app_token']}/tables/{cfg['table_id']}/records"

    async def fetch(self, cfg: dict[str, Any], limit: int) -> list[Item]:
        token, host = await _tenant_token()
        body = {"filter": {"conjunction": "and", "conditions": [
            {"field_name": cfg["status_field"], "operator": "is", "value": [cfg["todo_value"]]}]}}
        data = await _call("POST", f"{self._base(host, cfg)}/search?page_size={max(1, min(limit, 50))}", json=body,
                           token=token)
        items = []
        for r in (data.get("data") or {}).get("items") or []:
            f = r.get("fields") or {}
            if text_of(f.get(cfg["status_field"])).strip() != cfg["todo_value"]:
                continue                                   # 服务端过滤之外再核一次（单选 / 文本列形状不同）
            title = text_of(f.get(cfg["title_field"])).strip()
            context = _context(f, cfg)
            if not title and cfg.get("asin_field") and cfg.get("request_field"):
                asin = text_of(f.get(cfg["asin_field"])).strip()
                request = text_of(f.get(cfg["request_field"])).strip()
                if request and asin:
                    title = f"{request} · {asin}"
            if not title:
                continue
            description = text_of(f.get(cfg["body_field"])) if cfg.get("body_field") else ""
            items.append(Item(ref=str(r.get("record_id")), title=title[:200],
                              body="\n".join(filter(None, [*context, description])),
                              author=text_of(f.get(cfg["author_field"])) if cfg.get("author_field") else "",
                              url=cfg.get("url") or ""))
        return items

    async def _set(self, cfg: dict[str, Any], ref: str, fields: dict[str, Any]) -> None:
        token, host = await _tenant_token()
        await _call("PUT", f"{self._base(host, cfg)}/{ref}", json={"fields": fields}, token=token)

    async def started(self, cfg: dict[str, Any], item_ref: str, mission: dict[str, Any]) -> None:
        if cfg.get("doing_value"):
            await self._set(cfg, item_ref, {cfg["status_field"]: cfg["doing_value"]})

    async def writeback(self, cfg: dict[str, Any], item_ref: str, text: str, ok: bool) -> None:
        fields: dict[str, Any] = {}
        if ok and cfg.get("done_value"):
            fields[cfg["status_field"]] = cfg["done_value"]
        if cfg.get("result_field"):
            fields[cfg["result_field"]] = text[:5000]
        if fields:
            await self._set(cfg, item_ref, fields)
