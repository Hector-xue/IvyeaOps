"""Independent conversations only. No transport retries, account writes or redirects."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Protocol

import httpx

from app.core.errors import ServiceError


@dataclass(frozen=True)
class Balance:
    available: float
    account: str
    quota: float | None


class ShoppingChannel(Protocol):
    unit_cost: int
    sites: tuple[str, ...]

    async def balance(self, key: str) -> Balance: ...
    async def ask(self, key: str, task: dict, question: dict, token: str) -> dict: ...
    def parse(self, raw: dict, task: dict, question: dict) -> dict: ...


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _string(v):
    return str(v) if isinstance(v, (str, int, float)) else ""


def _cards(groups):
    cards = []
    if not isinstance(groups, list):
        raise ValueError
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("items"), list):
            raise ValueError
        for item in group["items"]:
            if not isinstance(item, dict):
                raise ValueError
            asin = _string(item.get("asin")).strip().upper()
            if not re.fullmatch("[A-Z0-9]{10}", asin):
                raise ValueError
            cards.append({"position": len(cards) + 1, "asin": asin, "title": _string(item.get("title")),
                              "price": _string(item.get("price")), "rating": _string(item.get("score")),
                              "reviews": _string(item.get("ratingsCount", item.get("ratingCount"))),
                              "reason": _string(item.get("describe") or item.get("description"))})
    return cards


class AmazonAlexa:
    unit_cost = 6
    sites = ("US", "JP")
    host = "https://scrapeapi.pangolinfo.com"

    async def _request(self, key, path, **kwargs):
        if not key:
            raise ServiceError(400, "请在系统配置中设置 Pangolinfo 密钥")
        headers = {"Authorization": "Bearer " + key}
        token = kwargs.pop("token", "")
        if token:
            headers["Idempotency-Key"] = token
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=180 if token else 15) as client:
                r = await client.request("POST" if token else "GET", self.host + path,
                                         headers=headers, **kwargs)
            # A vendor echo must not become part of exports, raw history or model prompts.
            payload = r.text.replace(key, "[redacted]")
            import json
            data = json.loads(payload)
            if not isinstance(data, dict):
                raise ValueError
            if r.status_code != 200:
                if not token:
                    raise ValueError
                return {"http_error": r.status_code, "response": data, "pointCost": data.get("pointCost")}
            return data
        except (httpx.HTTPError, ValueError, UnicodeError):
            raise ServiceError(502, "Pangolinfo 请求失败，请核对密钥、网络或额度，未自动重试") from None

    async def balance(self, key):
        result = await self._request(key, "/api/v3/account/usage")
        data = result.get("data")
        if (result.get("code") != 0 or result.get("pointCost") != 0 or not isinstance(data, dict)
                or not number(data.get("credits_remaining")) or not number(data.get("balance"))
                or data.get("frozen_balance") != 0 or data["credits_remaining"] != data["balance"]):
            raise ServiceError(409, "无法确认免费查询、可用余额或冻结状态，已停止采集")
        return Balance(data["credits_remaining"], _string(data.get("account_type")), data.get("total_quota"))

    async def ask(self, key, task, question, token):
        body = {"parserName": "amazonAlexa", "site": task["site"].lower(), "param": [question["prompt"]]}
        if question["mode"] == "asin":
            if task["site"] != "US":
                raise ServiceError(400, "商品详情上下文目前仅支持美国站")
            body["asin"] = task["asin"]
        return await self._request(key, "/api/v2/scrape", token=token, json=body)

    def parse(self, raw, task, question):
        failure = {"ok": False, "content": "", "position": None, "mention": False, "cards": []}
        if raw.get("code") != 0:
            code = raw.get("code", raw.get("http_error"))
            msg = "Amazon 拒答，请改写问题" if code == 9207 else "采集失败，请查看原始响应"
            return dict(failure, error=msg)
        try:
            answer, = raw["data"]["json"]
            if answer.get("status") != "answered":
                return dict(failure, error="Amazon 拒答或未取得有效回答")
            if answer["prompt"].strip() != question["prompt"].strip():
                return dict(failure, error="返回问题与发送内容不一致")
            expected = task["asin"] if question["mode"] == "asin" else ""
            if (answer.get("asin") or "").upper() != expected:
                return dict(failure, error="商品上下文与本次问题不一致")
            content = answer["content"]
            cards = _cards(answer.get("products", []))
            if not isinstance(content, str) or not (content.strip() or cards):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            return dict(failure, error="回答或商品卡结构异常，已排除")
        position = next((c["position"] for c in cards if c["asin"] == task["asin"]), None)
        brand = re.escape(task["brand"].strip())
        mentioned = bool(brand and re.search(r"(?<![A-Za-z0-9])" + brand + r"(?![A-Za-z0-9])", content, re.I))
        return {"ok": True, "content": content, "cards": cards, "position": position, "mention": mentioned, "error": ""}


CHANNELS: dict[str, ShoppingChannel] = {"alexa": AmazonAlexa()}
