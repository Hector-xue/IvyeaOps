"""隔离领星店铺取数。网页和管理员登记的只读 REST 接口共用同一份最小返回契约。"""

from __future__ import annotations

import json
import math
import re
import secrets
from urllib.parse import urlsplit

import httpx

from app.core import secrets as credentials
from app.core.errors import ServiceError
from . import state

LABEL = "领星自建 API"
_FIELDS = {"msku", "units_30d", "fba_available", "price"}


def validate(shop):
    if (not isinstance(shop, str) or shop != shop.strip() or not shop.isprintable()
            or not re.fullmatch(r"[\w .()（）&+\-]{1,64}", shop)):
        raise ServiceError(422, "请输入领星列表中的店铺全名，限 1 至 64 个字")
    return shop


def clean(values):
    if (not isinstance(values, dict) or not set(values) <= _FIELDS or len(values) < 2
            or not isinstance(values.get("msku"), str) or not values["msku"].strip()
            or not re.fullmatch(r"[\w .()（）&+\-/#]{1,100}", values["msku"])):
        raise ServiceError(422, "请核对领星商品的 MSKU 和指标，每次只接受一条记录")
    for key, value in values.items():
        if key == "msku":
            continue
        if (type(value) not in (float, int) or not 0 <= value < 10**12 or not math.isfinite(value)
                or (key != "price" and type(value) is not int)):
            raise ServiceError(422, "领星商品指标缺失或单位不符，未当作零")
    return dict(values)


def _endpoint(url):
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        raise ServiceError(422, "接口地址格式不正确") from None
    local = p.hostname in ("localhost", "127.0.0.1", "::1")
    if (not p.hostname or p.username is not None or port == 0 or p.query or p.fragment
            or not url.isascii() or re.search(r"[\\\s?#{}]", url)
            or not (p.scheme == "https" or (local and p.scheme == "http"))):
        raise ServiceError(422, "请填完整的 HTTPS 只读地址，去掉账号、参数和锚点。同机回环地址可用 HTTP")
    return local


def status():
    with state.db() as c:
        row = c.execute("SELECT endpoint, token<>'' AS has_token FROM shop_bridge WHERE id=1").fetchone()
    return {"enabled": bool(row), "endpoint": row["endpoint"] if row else "",
            "has_token": bool(row and row["has_token"])}


def configure(*, enabled, endpoint, token):
    if not enabled:
        with state.db(True) as c:
            c.execute("DELETE FROM shop_bridge WHERE id=1")
        return status()
    endpoint = endpoint.strip()
    local = _endpoint(endpoint)
    if token and (not re.fullmatch(r"[!-~]{1,2048}", token) or credentials.is_encrypted(token)):
        raise ServiceError(422, "请填写这个接口签发的 Bearer 令牌")
    if not token and not local:
        raise ServiceError(422, "远程接口需提供只读取数令牌")
    # 不沿用旧地址的密钥。重新登记会换版本，在途结果或旧店铺记录不能沿用。
    encrypted = credentials.encrypt(token)
    with state.db(True) as c:
        c.execute("INSERT OR REPLACE INTO shop_bridge VALUES(1,?,?,?)", (endpoint, encrypted, secrets.token_hex(8)))
    return status()


def revision():
    if not state.path().exists():
        return ""
    with state.db() as c:
        row = c.execute("SELECT rev FROM shop_bridge WHERE id=1").fetchone()
    return row[0] if row else ""


async def fetch(rev, shop, site, asin):
    with state.db() as c:
        row = c.execute("SELECT * FROM shop_bridge WHERE id=1 AND rev=?", (rev,)).fetchone()
    if not row:
        raise ServiceError(409, "领星接口已更改或移除，请重新选择")
    local = _endpoint(row["endpoint"])
    token = credentials.decrypt(row["token"])
    if not token and (row["token"] or not local):
        raise ServiceError(409, "请重新登记领星自建接口的令牌")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    params = {"shop": validate(shop), "site": site, "asin": asin}
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False) as client:
            async with client.stream("GET", row["endpoint"], params=params, headers=headers) as response:
                if response.status_code != 200:
                    raise ServiceError(502, f"领星自建接口返回 HTTP {response.status_code}，请核对地址和令牌")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 65536:
                        raise ServiceError(502, "领星自建接口返回过大，请只返回一条商品记录")
        body = json.loads(content)
    except (httpx.HTTPError, ValueError, RecursionError):
        raise ServiceError(502, "无法读取领星自建接口，请检查连接和 JSON 格式") from None
    if (not isinstance(body, dict) or body.get("success") is False or body.get("error")
            or str(body.get("code", 0)) not in ("0", "200", "OK")):
        raise ServiceError(502, "领星自建接口未返回成功结果")
    data = body.get("data")
    if not isinstance(data, dict) or any(data.get(k) != v for k, v in params.items()):
        raise ServiceError(422, "领星自建接口返回的店铺、站点或 ASIN 与请求不一致")
    return clean({k: data[k] for k in _FIELDS if k in data})
