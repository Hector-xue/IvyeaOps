"""桥令牌与审批凭据。

* **桥令牌**绑定「哪个用户、哪一轮、什么档位」。轮次结束由 agent 主动归还（release），
  没归还的 12 小时后失效。以前是固定 15 分钟、轮中不续，目标模式跑到一半就全 401。
* **审批凭据**绑定「哪一轮、哪个工具、哪一组参数」，用一次就作废。凭据号同时就是
  审批卡的 request_id，所以用户在网页上点「批准」时，ops 直接在这里记账 ——
  agent 说"用户批准了"不算数。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

TOKEN_MAX_AGE = 12 * 3600
GRANT_TTL = 30 * 60
_MAX = 5000

_lock = threading.Lock()
_revoked: dict[str, float] = {}
_grants: dict[str, "Grant"] = {}
_session_allow: dict[tuple[str, str], float] = {}


@dataclass
class Grant:
    id: str
    jti: str
    owner: str
    tool: str
    args_hash: str
    risk: str
    created: float
    approved: bool = False


def new_jti() -> str:
    return secrets.token_hex(12)


def args_hash(arguments: Any) -> str:
    raw = json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _prune(now: float) -> None:
    for store, ttl in ((_revoked, TOKEN_MAX_AGE), (_session_allow, TOKEN_MAX_AGE)):
        for k in [k for k, ts in store.items() if now - ts > ttl]:
            store.pop(k, None)
    for k in [k for k, g in _grants.items() if now - g.created > GRANT_TTL]:
        _grants.pop(k, None)
    while len(_grants) > _MAX:
        _grants.pop(next(iter(_grants)))


def revoke(jti: str) -> None:
    if not jti:
        return
    with _lock:
        now = time.time()
        _prune(now)
        _revoked[jti] = now
        for k in [k for k, g in _grants.items() if g.jti == jti]:
            _grants.pop(k, None)
        for k in [k for k in _session_allow if k[0] == jti]:
            _session_allow.pop(k, None)


def is_revoked(jti: str) -> bool:
    with _lock:
        return jti in _revoked


def session_allowed(jti: str, tool: str) -> bool:
    with _lock:
        return (jti, tool) in _session_allow


def create(jti: str, owner: str, tool: str, arguments: Any, risk: str) -> Grant:
    with _lock:
        now = time.time()
        _prune(now)
        g = Grant(secrets.token_hex(12), jti, owner, tool, args_hash(arguments), risk, now)
        _grants[g.id] = g
        return g


def find(grant_id: str) -> Optional[Grant]:
    with _lock:
        g = _grants.get(grant_id or "")
        return g if g and time.time() - g.created <= GRANT_TTL else None


def decide(grant_id: str, owner: str, choice: str) -> bool:
    """用户在审批卡上的选择。返回这张卡是不是一张工具凭据（不是就与这里无关）。"""
    with _lock:
        g = _grants.get(grant_id or "")
        if g is None:
            return False
        if g.owner != owner or choice not in ("approve", "session"):
            _grants.pop(g.id, None)
            return True
        g.approved = True
        # 「本会话同类都批准」= 只放行**这一个**工具，且对外动作不提供这一档
        if choice == "session" and g.risk == "R2":
            _session_allow[(g.jti, g.tool)] = time.time()
        return True


def consume(grant_id: str, jti: str, tool: str, arguments: Any) -> bool:
    """核销一张凭据。参数被改过、换了工具、换了轮次、没批准、已用过 → 都不行。"""
    with _lock:
        g = _grants.pop(grant_id or "", None)
        return bool(g and g.approved and g.jti == jti and g.tool == tool
                    and g.args_hash == args_hash(arguments)
                    and time.time() - g.created <= GRANT_TTL)


def reset_for_tests() -> None:
    with _lock:
        _revoked.clear()
        _grants.clear()
        _session_allow.clear()
