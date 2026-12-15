"""Claude Code：`claude auth status`（JSON）+ `claude -p /usage --output-format json`。

/usage 是本地命令，回包里 total_cost_usd = 0、不花额度。回答在 result 字段里是一段文字：
    Current session: 99% used · resets Dec 9, 8:29pm (America/Los_Angeles)
    Current week (all models): 54% used · resets Dec 15, 7:59am (America/Los_Angeles)
2.1.346 起中间多一段进度：
    Current session: 2% used · 9m of 5h · resets Dec 13, 11:10pm (America/Los_Angeles)
    Current week (all models): 97% used · day 6 of 7 · resets Dec 15, 8am (America/Los_Angeles)
后面还有「What's contributing」那一段，不是额度，读到就停。
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from .. import proc
from ..model import Snapshot, Window, failure, mask_account

USAGE_ARGS = ["-p", "/usage", "--output-format", "json", "--no-session-persistence",
              "--strict-mcp-config", "--setting-sources", ""]

# 只认「标签: N% used」开头，后面各段用 · 分隔、段数和顺序不固定（2.1.346 起在 used 和 resets
# 之间插了「9m of 5h」「day 6 of 7」），重置时间单独从「resets …」那一段取。
_LINE = re.compile(r"^\s*(current session|current week)(?:\s*\(([^)]*)\))?\s*:\s*(\d+(?:\.\d+)?)\s*%\s*used\b(.*)$",
                   re.I)
_RESET = re.compile(r"(?:^|[·•|])\s*resets?\s+(.+?)\s*(?=[·•|]|$)", re.I)
_STOP = ("what's contributing", "whats contributing", "last 24h", "last 7d")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MDT = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:,|\s+at)?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I)
_TIME = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", re.I)
_REL = re.compile(r"in\s+(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?", re.I)
_API_HINTS = ("estimated cost:", "spend limit:", "only available for", "not available for api", "api billing",
              "console account", "pay-as-you-go", "aws bedrock", "google vertex", "azure foundry")


def _hm(hour: int, minute: int, ampm: Optional[str]) -> tuple[int, int]:
    if ampm:
        hour = hour % 12 + (12 if ampm.lower() == "pm" else 0)
    return hour, minute


def parse_reset(text: str, now: Optional[float] = None) -> Optional[float]:
    """「Dec 9, 8:29pm (America/Los_Angeles)」「8:29pm (UTC)」「in 2h 15m」→ 时间戳。读不出回 None。"""
    if not text:
        return None
    now = time.time() if now is None else now
    tz_m = re.search(r"\(([^)]+)\)", text)
    try:
        tz = ZoneInfo(tz_m.group(1).strip()) if tz_m else None
    except Exception:  # noqa: BLE001 — 认不出的时区按本机时区算
        tz = None
    body = re.sub(r"\([^)]*\)", "", text).strip()
    ref = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now)
    m = _MDT.search(body)
    if m and m.group(1)[:3].lower() in _MONTHS:
        month, day = _MONTHS[m.group(1)[:3].lower()], int(m.group(2))
        hour, minute = _hm(int(m.group(3)), int(m.group(4) or 0), m.group(5))
        for year in (ref.year, ref.year + 1):          # 12 月看到「Jan 2」= 明年
            try:
                cand = ref.replace(year=year, month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0)
            except ValueError:
                return None
            if cand >= ref - timedelta(minutes=10):
                return cand.timestamp()
        return None
    m = _TIME.search(body)
    if m:
        hour, minute = _hm(int(m.group(1)), int(m.group(2) or 0), m.group(3))
        cand = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand < ref - timedelta(minutes=5):
            cand += timedelta(days=1)
        return cand.timestamp()
    m = _REL.search(body)
    if m and any(m.groups()):
        d, h, mi = (int(x or 0) for x in m.groups())
        return now + d * 86400 + h * 3600 + mi * 60
    return None


def parse_usage(text: str, now: Optional[float] = None) -> List[Window]:
    out: List[Window] = []
    for line in (text or "").splitlines():
        low = line.strip().lower()
        if low.startswith(_STOP):
            break
        m = _LINE.match(line)
        if not m:
            continue
        kind, scope, pct = m.group(1).lower(), (m.group(2) or "").strip(), float(m.group(3))
        rm = _RESET.search(m.group(4) or "")
        reset = rm.group(1) if rm else ""
        if kind == "current session":
            out.append(Window("session", "当前会话（5 小时）", pct, parse_reset(reset, now)))
        else:
            all_models = not scope or scope.lower() in ("all models", "all")
            out.append(Window("weekly" if all_models else f"weekly:{scope.lower()}",
                              "本周（全部模型）" if all_models else f"本周 · {scope}", pct, parse_reset(reset, now),
                              scope="全部模型" if all_models else scope))
    return out


def _plan(auth: dict) -> str:
    raw = str(auth.get("subscriptionType") or auth.get("planTier") or "").strip()
    return raw[:1].upper() + raw[1:] if raw else ""


def _api_mode(auth: dict) -> bool:
    method = str(auth.get("authMethod") or "").lower()
    provider = str(auth.get("apiProvider") or "firstparty").lower()
    return "api" in method or provider not in ("firstparty", "first_party", "")


class Claude:
    id, label, agent, exe, login = "claude", "Claude Code", "claude", "claude", "claude auth login"

    async def fetch(self, binary: str, config_dir: Optional[str] = None) -> Snapshot:
        """config_dir：读另一份配置目录里的账号（多账号切换用，见 services/cli_accounts）；不给就读当前生效的。"""
        env = {"CLAUDE_CONFIG_DIR": config_dir} if config_dir else None
        auth_r = await proc.run(binary, ["auth", "status"], timeout=12, env=env)
        auth = proc.json_in(auth_r.out) if not auth_r.timed_out else None
        if isinstance(auth, dict):
            if auth.get("loggedIn") is False:
                return failure(self.id, self.label, "not_logged_in", login=self.login)
            account = mask_account(str(auth.get("email") or auth.get("orgName") or ""))
            if _api_mode(auth):
                return Snapshot(self.id, self.label, status="no_quota", plan="API Key", account=account,
                                next_step="按用量计费，没有订阅额度窗口")
        elif proc.looks_logged_out(auth_r.text):
            return failure(self.id, self.label, "not_logged_in", login=self.login, raw=auth_r.text)
        else:
            account = ""
        r = await proc.run(binary, USAGE_ARGS, timeout=40, env=env)
        if r.timed_out:
            return failure(self.id, self.label, "timeout")
        data = proc.json_in(r.out)
        text = str((data or {}).get("result") or "") if isinstance(data, dict) else r.text
        windows = parse_usage(text)
        snap = Snapshot(self.id, self.label, plan=_plan(auth or {}), account=account, windows=windows)
        if windows:
            return snap
        if proc.looks_logged_out(text) or proc.looks_logged_out(r.text):
            return failure(self.id, self.label, "not_logged_in", login=self.login, raw=text or r.text)
        if any(h in text.lower() for h in _API_HINTS):
            snap.status, snap.next_step = "no_quota", "按用量计费，没有订阅额度窗口"
            return snap
        if "unknown" in r.text.lower() and "/usage" in r.text:
            return failure(self.id, self.label, "unsupported", raw=r.text)
        return failure(self.id, self.label, "failed", raw=text or r.text, detail="回答里没有额度那几行")
