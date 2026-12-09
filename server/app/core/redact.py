"""递归脱敏：诊断包、审计流水写盘前都过一遍，凭据只留前缀和长度。

原在 services/diagnostics 里；core.audit 也要用，core 不该反向依赖 services，
所以挪到 core（2026-12-08 解耦整改，见 ADR-0062）。diagnostics 原名再导出。
"""
from __future__ import annotations

import re
from typing import Any

# 字段名命中这些词就当凭据处理。宁可多脱一个（大不了少一条排障线索），
# 也不能漏一个（漏了就是把用户的密钥发到 GitHub issue 上）。
_SECRET_HINT = re.compile(
    r"(key|secret|token|password|passwd|hash|credential|cookie|session|auth|sign)",
    re.IGNORECASE,
)

# 兜底：不管字段叫什么名字，长得像凭据的值也脱。比如某个 base_url 里塞了 token，
# 或者用户把 key 填进了一个名字完全无关的框里。
_SECRET_VALUE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{12,}"          # OpenAI 系
    r"|gh[pousr]_[A-Za-z0-9]{16,}"      # GitHub
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"   # Slack
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.)"  # JWT
)


def _mask(value: str) -> str:
    """``sk-abc…`` → ``sk-***(len=51)``：保留前缀与长度，够判断填没填错。"""
    if not value:
        return ""
    prefix = value[:3] if len(value) > 8 else ""
    return f"{prefix}***(len={len(value)})"


def redact(obj: Any, _key_hint: str = "") -> Any:
    """递归脱敏。字典、列表、字符串都要走到——配置里有嵌套的 provider 列表，
    只脱顶层等于没脱。"""
    if isinstance(obj, dict):
        return {k: redact(v, _key_hint=str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v, _key_hint=_key_hint) for v in obj]
    if isinstance(obj, str):
        if obj and _SECRET_HINT.search(_key_hint or ""):
            return _mask(obj)
        if _SECRET_VALUE.search(obj):
            obj = _SECRET_VALUE.sub(lambda m: _mask(m.group(0)), obj)
        # 邮箱地址（买家来信那一项配的就是店铺邮箱）：只留首字母和域名 ——
        # 排障要知道是哪家邮箱，用不着知道是谁的。
        return _EMAIL.sub(lambda m: m.group(1)[:1] + "***@" + m.group(2), obj)
    return obj


_EMAIL = re.compile(r"\b([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
