"""ERP 账号登记表：同时接多个领星账号（多家公司 / 多个品牌），所有板块自动合并。

为什么要有它
------------
领星的一个账号下面可以挂很多卖家账号和站点（「欧洲-UK / 欧洲-DE / 日本-JP」），以前 ops 只认
**一个**领星账号 —— 两家公司、或者同一个老板分开注册的两个领星，只能二选一。现在可以加任意多个。

怎么做到下游一行不改
--------------------
全部领星调用都经过 ``lingxing_service.call_openapi`` 这一个口子，而领星的店铺都用 ``sid`` 标识。
所以只要让**每个店铺在 ops 里有一个全局唯一的 sid**，网关就能凭 sid 找到它属于哪个账号：

* 主账号（编号 0，就是「领星工具 → 配置」里那一套）：sid 原样不变 —— 老数据（经营分析数据仓、
  工单、缓存）零迁移。
* 新加的账号编号 k = 1, 2, 3 …（只增不复用）：对外 sid = 真实 sid + k × 1 亿。
  网关出站时还原成真实 sid 再签名请求，回包里的 sid 再改写回去。

不带 sid 的查询（店铺列表这类）逐个账号调一遍再合并。

provider 字段
-------------
预留给其它 ERP（积加 / 马帮 / 易仓 / 店小秘 …）。业务层（数据仓、规则引擎、店铺页、Agent 工具）
吃的是网关吐出来的「领星形状」的数据集；接一家新 ERP = 写一个适配器把它的接口翻成同样的数据集。
现在只有 ``lingxing`` 一种实现 —— 其它几家的开放平台文档要注册开发者才能看，字段不凭猜写。
见 ADR-0057。
"""
from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("ivyea.services.store_accounts")

#: 每个账号占的 sid 号段。领星的真实 sid 是自增整数（实测四位数），一亿足够宽。
SID_SPAN = 100_000_000
#: hub_settings 里存额外账号的键（JSON 数组，secret 字段单独加密，见 _crypt）。
SETTING_KEY = "lingxing_accounts"
PRIMARY_ID = "main"
PROVIDERS = ("lingxing",)
DEFAULT_HOST = "https://openapi.lingxing.com"

_lock = threading.Lock()


class AccountError(ValueError):
    """登记表校验失败 —— 消息直接给用户看。"""


@dataclass(frozen=True)
class Account:
    id: str
    index: int
    name: str
    provider: str
    host: str
    appid: str
    secret: str
    enabled: bool = True

    @property
    def primary(self) -> bool:
        return self.index == 0

    @property
    def configured(self) -> bool:
        return bool(self.host and self.appid and self.secret)

    def public(self) -> Dict[str, Any]:
        """给界面的那份：不带 secret 原文。"""
        return {
            "id": self.id, "index": self.index, "name": self.name, "provider": self.provider,
            "host": self.host, "appid": self.appid, "has_secret": bool(self.secret),
            "enabled": self.enabled, "primary": self.primary, "configured": self.configured,
        }


# ── 读写 ────────────────────────────────────────────────────────────────────

def _crypt(item: Dict[str, Any], fn) -> Dict[str, Any]:
    out = dict(item)
    if isinstance(out.get("secret"), str) and out["secret"]:
        out["secret"] = fn(out["secret"])
    return out


def _load_extra_raw() -> List[Dict[str, Any]]:
    from app.core import hub_settings, secrets as _secrets
    blob = hub_settings.get(SETTING_KEY) or ""
    if isinstance(blob, list):
        raw = blob
    else:
        text = str(blob).strip()
        if not text:
            return []
        try:
            raw = json.loads(text)
        except ValueError:
            logger.warning("领星账号登记表损坏，按空处理（文件里原样保留，未覆盖）")
            return []
    items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    return [_crypt(x, _secrets.decrypt) for x in items]


def _save_extra_raw(items: List[Dict[str, Any]]) -> None:
    from app.core import hub_settings, secrets as _secrets
    on_disk = [_crypt(x, _secrets.encrypt) for x in items]
    hub_settings.save({SETTING_KEY: json.dumps(on_disk, ensure_ascii=False)})


def primary() -> Account:
    """主账号：直接读老配置项，界面上「领星工具 → 配置」改的就是它。"""
    from app.core import hub_settings as _hs
    return Account(
        id=PRIMARY_ID, index=0,
        name=str(_hs.get("lingxing_primary_name") or "").strip() or "主账号",
        provider="lingxing",
        host=str(_hs.get("lingxing_openapi_host") or DEFAULT_HOST).strip().rstrip("/"),
        appid=str(_hs.get("lingxing_openapi_appid") or "").strip(),
        secret=str(_hs.get("lingxing_openapi_secret") or "").strip(),
        enabled=True,
    )


def _from_raw(x: Dict[str, Any]) -> Optional[Account]:
    try:
        index = int(x.get("index"))
    except (TypeError, ValueError):
        return None
    if index < 1:
        return None
    acc_id = str(x.get("id") or "").strip()
    if not acc_id:
        return None
    return Account(
        id=acc_id, index=index, name=str(x.get("name") or acc_id).strip()[:40],
        provider=str(x.get("provider") or "lingxing"),
        host=str(x.get("host") or DEFAULT_HOST).strip().rstrip("/"),
        appid=str(x.get("appid") or "").strip(), secret=str(x.get("secret") or "").strip(),
        enabled=bool(x.get("enabled", True)),
    )


def extras() -> List[Account]:
    out = [a for a in (_from_raw(x) for x in _load_extra_raw()) if a is not None]
    return sorted(out, key=lambda a: a.index)


def all_accounts() -> List[Account]:
    return [primary(), *extras()]


def active() -> List[Account]:
    """真正会去调接口的账号：配置齐了、没停用。主账号排第一。"""
    return [a for a in all_accounts() if a.enabled and a.configured]


def by_id(acc_id: str) -> Optional[Account]:
    for a in all_accounts():
        if a.id == acc_id:
            return a
    return None


def by_index(index: int) -> Optional[Account]:
    for a in all_accounts():
        if a.index == index:
            return a
    return None


def is_multi() -> bool:
    """有没有启用的**额外**账号。没有时网关走老路径，一个字节都不变。"""
    return any(a.index > 0 for a in active())


# ── sid 换算 ────────────────────────────────────────────────────────────────

def to_global(acct: Account, sid: Any) -> Any:
    """真实 sid → 全局 sid。保留原类型（int 进 int 出、数字字符串进字符串出）。"""
    if acct.index == 0:
        return sid
    if isinstance(sid, bool):
        return sid
    if isinstance(sid, int):
        return sid + acct.index * SID_SPAN
    if isinstance(sid, str) and sid.strip().lstrip("-").isdigit():
        return str(int(sid) + acct.index * SID_SPAN)
    return sid


def split_sid(value: Any) -> Tuple[int, Any]:
    """全局 sid → (账号编号, 真实 sid)，类型同上。认不出的原样归主账号。"""
    if isinstance(value, bool):
        return 0, value
    if isinstance(value, int):
        return value // SID_SPAN, value % SID_SPAN
    if isinstance(value, str) and value.strip().isdigit():
        n = int(value)
        return n // SID_SPAN, str(n % SID_SPAN)
    return 0, value


_SID_KEYS = ("sid", "sids")


def _sid_items(value: Any) -> Tuple[str, List[Any]]:
    """把 sid 参数拆成单个值。返回 (形状, 值列表)：形状决定怎么拼回去。"""
    if isinstance(value, list):
        return "list", list(value)
    if isinstance(value, str) and "," in value:
        return "csv", [v.strip() for v in value.split(",") if v.strip()]
    return "scalar", [value]


def _join(shape: str, items: List[Any]) -> Any:
    if shape == "list":
        return items
    if shape == "csv":
        return ",".join(str(x) for x in items)
    return items[0]


def plan(params: Dict[str, Any], accounts: Iterable[Account]) -> List[Tuple[Account, Dict[str, Any]]]:
    """一次网关调用该发给哪些账号、各带什么参数。

    * 参数里有 sid / sids：按号段分组，各账号只拿到自己的店（还原成真实 sid）。
      号段对应的账号不存在或已停用 → 那几个 sid 丢掉（不会误发给主账号）。
    * 都没有：发给每个账号，参数原样。
    """
    accs = list(accounts)
    by_idx = {a.index: a for a in accs}
    present = [k for k in _SID_KEYS if k in params and params.get(k) not in (None, "", [])]
    if not present:
        return [(a, dict(params)) for a in accs]
    groups: Dict[int, Dict[str, Any]] = {}
    for key in present:
        shape, items = _sid_items(params[key])
        buckets: Dict[int, List[Any]] = {}
        for it in items:
            idx, real = split_sid(it)
            buckets.setdefault(idx, []).append(real)
        for idx, reals in buckets.items():
            groups.setdefault(idx, {})[key] = _join(shape, reals)
    out: List[Tuple[Account, Dict[str, Any]]] = []
    for idx in sorted(groups):
        acct = by_idx.get(idx)
        if acct is None:
            logger.info("sid 号段 %s 没有对应的启用账号，丢弃这部分店铺", idx)
            continue
        p = dict(params)
        p.update(groups[idx])
        out.append((acct, p))
    return out


def rewrite_sids(payload: Any, acct: Account) -> Any:
    """回包里的 sid 改写成全局 sid（只有额外账号需要）。原地改，返回同一个对象。"""
    if acct.index == 0:
        return payload
    stack = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for k, v in list(node.items()):
                if k == "sid" and not isinstance(v, (dict, list)):
                    node[k] = to_global(acct, v)
                elif isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(node, list):
            stack.extend(x for x in node if isinstance(x, (dict, list)))
    return payload


def tag_sellers(payload: Any, acct: Account) -> Any:
    """店铺列表每一行打上它属于哪个 ERP 账号（界面按「账号 → 卖家账号 → 站点」分组用）。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list):
        for row in data:
            if isinstance(row, dict):
                row["erp_account"] = acct.id
                row["erp_account_name"] = acct.name
    return payload


_LIST_KEYS = ("list", "records", "rows", "items")


def merge(results: List[Tuple[Account, Dict[str, Any]]]) -> Dict[str, Any]:
    """多个账号的回包合成一个。只合并认得出的列表形状；认不出就取第一个账号的。"""
    if not results:
        return {"code": 0, "data": []}
    if len(results) == 1:
        return results[0][1]
    first = dict(results[0][1])
    datas = [r.get("data") for _, r in results]
    if all(isinstance(d, list) for d in datas):
        first["data"] = [x for d in datas for x in d]
    elif all(isinstance(d, dict) for d in datas):
        merged = dict(datas[0])
        key = next((k for k in _LIST_KEYS if all(isinstance(d.get(k), list) for d in datas)), None)
        if key is None:
            return first
        merged[key] = [x for d in datas for x in d[key]]
        if all(isinstance(d.get("total"), (int, float)) for d in datas):
            merged["total"] = sum(d["total"] for d in datas)
        first["data"] = merged
    else:
        return first
    if all(isinstance(r.get("total"), (int, float)) for _, r in results):
        first["total"] = sum(r["total"] for _, r in results)
    return first


# ── 增删改 ──────────────────────────────────────────────────────────────────

_ID_RE = re.compile(r"[^a-z0-9_-]+")


def _slug(name: str, taken: Iterable[str]) -> str:
    base = _ID_RE.sub("-", (name or "").lower()).strip("-")[:24] or "acct"
    taken = set(taken)
    cand, n = base, 2
    while cand in taken or cand == PRIMARY_ID:
        cand, n = f"{base}-{n}", n + 1
    return cand


def upsert(item: Dict[str, Any]) -> Account:
    """新增或修改一个额外账号。secret 留空 = 沿用原来的（界面不回显密钥）。"""
    name = str(item.get("name") or "").strip()[:40]
    host = str(item.get("host") or DEFAULT_HOST).strip().rstrip("/")
    appid = str(item.get("appid") or "").strip()
    secret = str(item.get("secret") or "").strip()
    provider = str(item.get("provider") or "lingxing")
    if provider not in PROVIDERS:
        raise AccountError(f"暂不支持 {provider}（目前只能接领星）")
    if not name:
        raise AccountError("给这个账号起个名字，比如公司名或品牌名")
    if not host.startswith("https://"):
        raise AccountError("接口地址必须以 https:// 开头")
    if not appid:
        raise AccountError("AppId 不能为空")
    with _lock:
        raw = _load_extra_raw()
        acc_id = str(item.get("id") or "").strip()
        existing = next((x for x in raw if x.get("id") == acc_id), None) if acc_id else None
        if acc_id and existing is None:
            raise AccountError("账号不存在（可能已被删除），刷新后再试")
        prim = primary()
        if prim.appid and appid == prim.appid:
            raise AccountError("这个 AppId 就是主账号，不用重复添加")
        if any(x.get("appid") == appid and x is not existing for x in raw):
            raise AccountError("这个 AppId 已经添加过了")
        if existing is not None:
            existing.update(name=name, host=host, appid=appid, provider=provider,
                            enabled=bool(item.get("enabled", existing.get("enabled", True))))
            if secret:
                existing["secret"] = secret
            target = existing
        else:
            if not secret:
                raise AccountError("AppSecret 不能为空")
            # 编号只增不复用：删掉的账号的号段不能分给新账号，不然旧数据会串店
            used = [int(x.get("index") or 0) for x in raw] + [int(x) for x in _retired_indexes()]
            target = {"id": _slug(name, [x.get("id", "") for x in raw]), "index": max(used + [0]) + 1,
                      "name": name, "provider": provider, "host": host, "appid": appid,
                      "secret": secret, "enabled": bool(item.get("enabled", True))}
            raw.append(target)
        _save_extra_raw(raw)
    acct = _from_raw(target)
    assert acct is not None
    return acct


def _retired_indexes() -> List[int]:
    from app.core import hub_settings as _hs
    try:
        return [int(x) for x in json.loads(str(_hs.get("lingxing_accounts_retired") or "[]"))]
    except (ValueError, TypeError):
        return []


def remove(acc_id: str) -> bool:
    from app.core import hub_settings as _hs
    with _lock:
        raw = _load_extra_raw()
        hit = next((x for x in raw if x.get("id") == acc_id), None)
        if hit is None:
            return False
        rest = [x for x in raw if x is not hit]
        retired = sorted(set(_retired_indexes() + [int(hit.get("index") or 0)]))
        _hs.save({"lingxing_accounts_retired": json.dumps(retired)})
        _save_extra_raw(rest)
    return True


def rename_primary(name: str) -> None:
    from app.core import hub_settings as _hs
    _hs.save({"lingxing_primary_name": (name or "").strip()[:40]})


def label_for_sid(sid: Any) -> str:
    """店铺属于哪个账号的名字（只有多账号时界面才显示它）。"""
    idx, _ = split_sid(sid)
    acct = by_index(idx)
    return acct.name if acct else ""
