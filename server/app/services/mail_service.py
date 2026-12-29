"""买家来信：IMAP 只读收信 → 分类 → 起草回复 → 人点「发送」才经 SMTP 发出。

边界（维护者 2026-11-29 拍板）
------------------------------
* **只处理亚马逊相关邮件**：发件人域名是 amazon.<站点>（含 marketplace.amazon.* 的买家消息、
  亚马逊卖家通知）。其他邮件**只记数量，不读正文、不存**。筛选尽量放在服务器端做
  （IMAP SEARCH FROM），服务器不支持时才在本地看一眼发件人，看完即丢。
* **只读收信**：所有 FETCH 都用 BODY.PEEK —— 不会把用户邮箱里的邮件标成已读。
* **发信必须人点**：起草的回复存在本地，「发送」按钮是唯一出口；每次发送留审计。
* 正文只存本机 `data/mail.sqlite3`，不外传；诊断包不带它。

为什么买家消息的回复必须从同一个邮箱发
--------------------------------------
亚马逊的买家消息是经 marketplace.amazon.* 中转的匿名地址。回复只有从卖家中心里登记的
那个邮箱发出，亚马逊才会转给买家 —— 所以收和发用同一个邮箱，不提供「另配发件邮箱」。
"""
from __future__ import annotations

import asyncio
import email
import email.utils
import hashlib
import html
import imaplib
import json
import logging
import re
import smtplib
import sqlite3
import ssl
import time
from contextlib import contextmanager
from email.header import decode_header, make_header
from email.message import EmailMessage
from typing import Any, Dict, Iterator, List, Optional, Tuple

from app.core import hub_settings as _hs
from app.core.config import settings
from app.services import mail_providers

logger = logging.getLogger("ivyea.services.mail")

CATEGORIES = ("退换货", "物流", "产品问题", "差评风险", "发票", "其他")
NOTICE = "平台通知"
REPLY_WINDOW_S = 24 * 3600          # 亚马逊考核：买家消息 24 小时内回复
FIRST_SYNC_DAYS = 7                 # 第一次接上只回看 7 天
MAX_PER_SYNC = 60                   # 每轮最多取这么多封亚马逊邮件的正文
MAX_BODY = 20000                    # 正文最多存这么多字
_IMAP_TIMEOUT = 30

# amazon.com / amazon.co.uk / amazon.com.mx / marketplace.amazon.de …
# 注意排除 amazonses.com（很多无关的发件人用 SES 发信）—— 必须是 amazon.<tld> 本身或它的子域。
_AMAZON_DOMAIN = re.compile(r"(^|\.)amazon\.(com|[a-z]{2}|co\.[a-z]{2}|com\.[a-z]{2})$")
_ORDER_ID = re.compile(r"\b(\d{3}-\d{7}-\d{7})\b")
_ASIN = re.compile(r"\b(B0[A-Z0-9]{8})\b")


# ── 存储 ────────────────────────────────────────────────────────────────────

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS mail_messages (
        id           TEXT PRIMARY KEY NOT NULL,
        uid          INTEGER NOT NULL DEFAULT 0,
        uidvalidity  TEXT NOT NULL DEFAULT '',
        message_id   TEXT NOT NULL DEFAULT '',
        kind         TEXT NOT NULL DEFAULT 'buyer',
        from_addr    TEXT NOT NULL DEFAULT '',
        from_name    TEXT NOT NULL DEFAULT '',
        reply_to     TEXT NOT NULL DEFAULT '',
        subject      TEXT NOT NULL DEFAULT '',
        received_at  REAL NOT NULL DEFAULT 0,
        body         TEXT NOT NULL DEFAULT '',
        order_id     TEXT NOT NULL DEFAULT '',
        asin         TEXT NOT NULL DEFAULT '',
        category     TEXT NOT NULL DEFAULT '',
        urgency      TEXT NOT NULL DEFAULT 'normal',
        summary      TEXT NOT NULL DEFAULT '',
        classified_by TEXT NOT NULL DEFAULT '',
        status       TEXT NOT NULL DEFAULT 'new',
        draft        TEXT NOT NULL DEFAULT '',
        drafted_at   REAL NOT NULL DEFAULT 0,
        replied_at   REAL NOT NULL DEFAULT 0,
        replied_by   TEXT NOT NULL DEFAULT '',
        created_at   REAL NOT NULL DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_mail_status ON mail_messages(status, received_at DESC);",
    "CREATE INDEX IF NOT EXISTS idx_mail_received ON mail_messages(received_at DESC);",
    """
    CREATE TABLE IF NOT EXISTS mail_state (
        k TEXT PRIMARY KEY NOT NULL,
        v TEXT NOT NULL DEFAULT ''
    );
    """,
)

# status：new（刚收到）→ classified → drafted（有草稿，等人发）→ replied / ignored；
# 平台通知：notice（不用回）→ done（看过、处理了）。
OPEN_STATUSES = ("new", "classified", "drafted")


def _db_path():
    return settings.data_dir / "mail.sqlite3"


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(_db_path()), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        for stmt in _SCHEMA:
            c.execute(stmt)
        yield c
        c.commit()
    finally:
        c.close()


def _state_get(c: sqlite3.Connection, k: str, default: str = "") -> str:
    row = c.execute("SELECT v FROM mail_state WHERE k=?", (k,)).fetchone()
    return row["v"] if row else default


def _state_set(c: sqlite3.Connection, k: str, v: Any) -> None:
    c.execute("INSERT INTO mail_state(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
              (k, str(v)))


def _row(r: sqlite3.Row, with_body: bool = False) -> Dict[str, Any]:
    d = dict(r)
    if not with_body:
        d.pop("body", None)
    d["deadline"] = (d["received_at"] + REPLY_WINDOW_S) if d.get("kind") == "buyer" else 0
    return d


# ── 解析 ────────────────────────────────────────────────────────────────────

def _decode(value: Any) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:  # noqa: BLE001 —— 编码乱的标题也要能显示个大概
        return str(value)


def is_amazon_sender(addr: str) -> bool:
    dom = (addr or "").rsplit("@", 1)[-1].strip().lower().rstrip(">")
    return bool(_AMAZON_DOMAIN.search(dom))


def _kind(addr: str) -> str:
    dom = (addr or "").rsplit("@", 1)[-1].lower()
    return "buyer" if dom.startswith("marketplace.amazon.") else "notice"


def _html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n\n", s).strip()


def _body_text(msg: email.message.Message) -> str:
    plain, rich = "", ""
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not rich:
            rich = text
    return (plain or _html_to_text(rich)).strip()


def extract_buyer_message(body: str) -> str:
    """亚马逊买家消息的邮件里，买家原话夹在 Begin message / End message 之间。"""
    m = re.search(r"-{3,}\s*Begin message\s*-{3,}(.*?)-{3,}\s*End message\s*-{3,}", body, re.S | re.I)
    return (m.group(1) if m else body).strip()


def parse_message(raw: bytes) -> Dict[str, Any]:
    msg = email.message_from_bytes(raw)
    name, addr = email.utils.parseaddr(_decode(msg.get("From")))
    _, reply_to = email.utils.parseaddr(_decode(msg.get("Reply-To")))
    try:
        received = email.utils.parsedate_to_datetime(msg.get("Date")).timestamp()
    except Exception:  # noqa: BLE001
        received = time.time()
    body = _body_text(msg)[:MAX_BODY]
    order = _ORDER_ID.search(body) or _ORDER_ID.search(_decode(msg.get("Subject")))
    asin = _ASIN.search(body)
    return {
        "message_id": str(msg.get("Message-ID") or "").strip(),
        "from_addr": addr.lower(), "from_name": name, "reply_to": (reply_to or addr).lower(),
        "subject": _decode(msg.get("Subject"))[:300], "received_at": received,
        "body": body, "order_id": order.group(1) if order else "", "asin": asin.group(1) if asin else "",
        "kind": _kind(addr),
    }


# ── 分类 ────────────────────────────────────────────────────────────────────

_RULES: List[Tuple[str, Tuple[str, ...]]] = [
    ("差评风险", ("a-to-z", "a to z", "claim", "chargeback", "negative feedback", "bad review", "1 star",
               "one star", "report you", "scam", "fraud", "差评", "投诉")),
    ("退换货", ("return", "refund", "exchange", "replacement", "money back", "rücksendung", "erstattung",
             "retour", "remboursement", "devolución", "reembolso", "返品", "返金", "退货", "退款", "换货")),
    ("物流", ("where is my", "tracking", "not received", "haven't received", "have not received", "delivery",
            "shipping", "shipped", "lieferung", "livraison", "envío", "配送", "届かない", "物流", "没收到", "快递")),
    ("产品问题", ("broken", "defect", "damaged", "not working", "doesn't work", "does not work", "stopped working",
              "missing part", "wrong item", "kaputt", "cassé", "roto", "壊れ", "故障", "坏了", "质量")),
    ("发票", ("invoice", "vat", "receipt", "rechnung", "facture", "factura", "fattura", "領収書", "发票")),
]
_NOTICE_HIGH = ("deactivat", "suspend", "policy violation", "account health", "at risk", "action required",
                "removed", "blocked", "停用", "违规", "冻结", "风险", "下架")


def rule_classify(kind: str, subject: str, body: str) -> Dict[str, str]:
    text = f"{subject}\n{body}".lower()
    if kind == "notice":
        high = any(k in text for k in _NOTICE_HIGH)
        return {"category": NOTICE, "urgency": "high" if high else "low", "summary": subject[:80]}
    cat = next((c for c, needles in _RULES if any(n in text for n in needles)), "其他")
    urgency = "high" if cat == "差评风险" else "normal"
    return {"category": cat, "urgency": urgency, "summary": ""}


def _parse_json_obj(text: str) -> Dict[str, Any]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


async def ai_classify(subject: str, message: str) -> Optional[Dict[str, str]]:
    """AI 分类；拿不到合法结果就返回 None，由规则兜底。"""
    from app.services import ai_synthesis_service as ai
    prompt = (
        "你是亚马逊卖家的客服主管。下面是一封买家通过亚马逊发来的消息，请判断类别和紧急程度。\n"
        f"类别只能是其中之一：{ '、'.join(CATEGORIES) }。\n"
        "紧急程度只能是 high / normal / low：提到 A-to-Z 索赔、差评、投诉、要求立刻处理的算 high。\n"
        "summary 用一句中文概括买家要什么（30 字以内）。\n"
        '只输出 JSON，例如 {"category":"物流","urgency":"normal","summary":"买家问包裹什么时候到"}。\n\n'
        f"标题：{subject}\n消息：\n{message[:4000]}"
    )
    try:
        text = await asyncio.wait_for(ai.generate_text(prompt, inject_retrieval=False), timeout=90)
    except Exception as exc:  # noqa: BLE001
        logger.info("买家来信 AI 分类失败，改用规则：%s", exc)
        return None
    obj = _parse_json_obj(text)
    cat = str(obj.get("category") or "")
    urg = str(obj.get("urgency") or "")
    if cat not in CATEGORIES or urg not in ("high", "normal", "low"):
        return None
    return {"category": cat, "urgency": urg, "summary": str(obj.get("summary") or "")[:80]}


# ── IMAP ────────────────────────────────────────────────────────────────────

class MailError(RuntimeError):
    pass


def _cfg() -> Dict[str, Any]:
    cfg = _hs.load()
    cfg["mail_password"] = str(_hs.get("mail_password") or "")
    return cfg


def is_configured(cfg: Optional[Dict[str, Any]] = None) -> bool:
    cfg = cfg or _cfg()
    return bool(str(cfg.get("mail_address") or "").strip() and str(cfg.get("mail_password") or "").strip())


def _imap_login(cfg: Dict[str, Any]) -> imaplib.IMAP4_SSL:
    srv = mail_providers.resolve(cfg)
    if not srv.get("supported"):
        raise MailError(srv.get("hint") or "这个邮箱暂不支持")
    if not srv.get("imap_host"):
        raise MailError("认不出收信服务器：在「高级」里填上 IMAP 服务器")
    try:
        m = imaplib.IMAP4_SSL(srv["imap_host"], int(srv["imap_port"]),
                              ssl_context=ssl.create_default_context(), timeout=_IMAP_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        raise MailError(f"连接收信服务器 {srv['imap_host']} 失败：{type(exc).__name__}: {exc}") from exc
    try:
        m.login(str(cfg["mail_address"]).strip(), str(cfg["mail_password"]).strip())
    except imaplib.IMAP4.error as exc:
        _safe_logout(m)
        raise MailError(f"登录失败（authentication failed）：{_text(exc)}") from exc
    # 网易系（163 / 126 / yeah）不发 IMAP ID 就拒绝 SELECT（报 Unsafe Login）。
    # 支持 ID 的服务器都能收；不支持的不发。
    try:
        if "ID" in [c.upper() for c in m.capabilities]:
            imaplib.Commands.setdefault("ID", ("AUTH", "SELECTED"))
            m._simple_command("ID", '("name" "IvyeaOps" "version" "1.0" "vendor" "IvyeaOps")')  # noqa: SLF001
    except Exception:  # noqa: BLE001
        logger.debug("IMAP ID 命令失败（旁路）", exc_info=True)
    return m


def _safe_logout(m: imaplib.IMAP4) -> None:
    try:
        m.logout()
    except Exception:  # noqa: BLE001 —— 退出失败不影响结果
        logger.debug("IMAP 退出失败（旁路）", exc_info=True)


def _text(x: Any) -> str:
    if isinstance(x, bytes):
        return x.decode("utf-8", errors="replace")
    if isinstance(x, (list, tuple)):
        return " ".join(_text(i) for i in x)
    return str(x)


def _select_inbox(m: imaplib.IMAP4_SSL) -> Tuple[int, str]:
    typ, data = m.select("INBOX", readonly=True)
    if typ != "OK":
        raise MailError(f"打不开收件箱：{_text(data)}")
    uv = _text((m.response("UIDVALIDITY")[1] or [b""])[0])
    return int(_text(data[0]) or 0), uv


def _uid_search(m: imaplib.IMAP4_SSL, *criteria: str) -> List[int]:
    typ, data = m.uid("SEARCH", None, *criteria)
    if typ != "OK":
        raise MailError(f"搜索失败：{_text(data)}")
    return [int(x) for x in _text(data[0]).split() if x.isdigit()]


def _fetch_from(m: imaplib.IMAP4_SSL, uids: List[int]) -> Dict[int, str]:
    """只取发件人一行（服务器不支持按发件人搜索时的兜底）。看完即丢，不落盘。"""
    out: Dict[int, str] = {}
    for i in range(0, len(uids), 100):
        chunk = ",".join(str(u) for u in uids[i:i + 100])
        typ, data = m.uid("FETCH", chunk, "(UID BODY.PEEK[HEADER.FIELDS (FROM)])")
        if typ != "OK":
            raise MailError("收信失败：发件人信息读取失败，下轮重试")
        for item in data:
            if not isinstance(item, tuple):
                continue
            mu = re.search(rb"UID (\d+)", item[0])
            if mu:
                _, addr = email.utils.parseaddr(_decode(email.message_from_bytes(item[1]).get("From")))
                out[int(mu.group(1))] = addr
    if set(out) != set(uids):
        raise MailError("收信失败：发件人信息不完整，下轮重试")
    return out


def _fetch_full(m: imaplib.IMAP4_SSL, uid: int) -> Optional[bytes]:
    typ, data = m.uid("FETCH", str(uid), "(RFC822.SIZE BODY.PEEK[])")
    if typ != "OK":
        return None
    for item in data:
        if isinstance(item, tuple) and len(item) == 2:
            return item[1]
    return None


def probe(cfg: Optional[Dict[str, Any]] = None, deep: bool = False) -> Dict[str, Any]:
    """连接检查：登录 + 打开收件箱（只读）；deep 再试 SMTP 登录并数一下近 30 天的亚马逊来信。"""
    cfg = cfg or _cfg()
    m = _imap_login(cfg)
    try:
        total, _ = _select_inbox(m)
        amazon = None
        if deep:
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - 30 * 86400))
            try:
                cands = _uid_search(m, "SINCE", since, "FROM", '"amazon"')
                senders = _fetch_from(m, cands[-300:])
                amazon = sum(1 for a in senders.values() if is_amazon_sender(a))
            except Exception:  # noqa: BLE001 —— 数不出来不影响「连上了」
                amazon = None
    finally:
        _safe_logout(m)
    if deep:
        _smtp_login(cfg).quit()
    return {"ok": True, "inbox_total": total, "amazon_30d": amazon}


def _smtp_login(cfg: Dict[str, Any]) -> smtplib.SMTP:
    srv = mail_providers.resolve(cfg)
    if not srv.get("smtp_host"):
        raise MailError("认不出发信服务器：在「高级」里填上 SMTP 服务器")
    try:
        if srv.get("smtp_ssl", True):
            s: smtplib.SMTP = smtplib.SMTP_SSL(srv["smtp_host"], int(srv["smtp_port"]), timeout=_IMAP_TIMEOUT,
                                               context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(srv["smtp_host"], int(srv["smtp_port"]), timeout=_IMAP_TIMEOUT)
            s.starttls(context=ssl.create_default_context())
    except Exception as exc:  # noqa: BLE001
        raise MailError(f"连接发信服务器 {srv['smtp_host']} 失败：{type(exc).__name__}: {exc}") from exc
    try:
        s.login(str(cfg["mail_address"]).strip(), str(cfg["mail_password"]).strip())
    except smtplib.SMTPAuthenticationError as exc:
        s.close()
        raise MailError(f"发信登录失败（authentication failed）：{_text(exc.smtp_error)}") from exc
    return s


def _msg_id(uidvalidity: str, uid: int, message_id: str) -> str:
    base = message_id or f"{uidvalidity}:{uid}"
    return hashlib.sha1(base.encode("utf-8", errors="replace")).hexdigest()[:16]


def sync_once(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """收一轮。返回新增几封亚马逊邮件、几封其他邮件（只计数）。同步阻塞，调用方放线程里跑。"""
    cfg = cfg or _cfg()
    if not is_configured(cfg):
        return {"ok": False, "skipped": "unconfigured"}
    m = _imap_login(cfg)
    added: List[str] = []
    other = 0
    try:
        _, uidvalidity = _select_inbox(m)
        with _conn() as c:
            last_uv = _state_get(c, "uidvalidity")
            last_uid = int(_state_get(c, "last_uid", "0") or 0)
        if last_uv != uidvalidity:
            last_uid = 0   # 邮箱被重建 / 换了邮箱：UID 作废，从头按日期回看
        if last_uid:
            new_uids = [u for u in _uid_search(m, "UID", f"{last_uid + 1}:*") if u > last_uid]
        else:
            since = time.strftime("%d-%b-%Y", time.gmtime(time.time() - FIRST_SYNC_DAYS * 86400))
            new_uids = _uid_search(m, "SINCE", since)
        if not new_uids:
            return {"ok": True, "added": 0, "other": 0}
        lo = min(new_uids)
        # 先让服务器按发件人筛一遍；不支持就退回本地看发件人。
        try:
            cand = set(_uid_search(m, "UID", f"{lo}:*", "FROM", '"amazon"')) & set(new_uids)
        except Exception:  # noqa: BLE001 —— 不支持 FROM 搜索时只取发件人
            cand = set(new_uids)
        senders = _fetch_from(m, sorted(cand))
        amazon_uids = sorted(u for u, a in senders.items() if is_amazon_sender(a))
        # 按 UID 从小到大处理。只确认已经完成的一段，超额邮件及其后的计数留到下一轮。
        if len(amazon_uids) > MAX_PER_SYNC:
            new_uids = [u for u in new_uids if u < amazon_uids[MAX_PER_SYNC]]
            amazon_uids = amazon_uids[:MAX_PER_SYNC]
        other = len(new_uids) - len(amazon_uids)
        for uid in amazon_uids:
            raw = _fetch_full(m, uid)
            if not raw:
                # 本轮游标不前移。之前已落库的正文重试时按消息 ID 去重。
                raise MailError("收信失败：正文不完整，下轮重试")
            p = parse_message(raw)
            if not is_amazon_sender(p["from_addr"]):
                continue
            mid = _msg_id(uidvalidity, uid, p["message_id"])
            with _conn() as c:
                if c.execute("SELECT 1 FROM mail_messages WHERE id=?", (mid,)).fetchone():
                    continue
                status = "notice" if p["kind"] == "notice" else "new"
                c.execute(
                    "INSERT INTO mail_messages(id, uid, uidvalidity, message_id, kind, from_addr, from_name,"
                    " reply_to, subject, received_at, body, order_id, asin, status, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (mid, uid, uidvalidity, p["message_id"], p["kind"], p["from_addr"], p["from_name"],
                     p["reply_to"], p["subject"], p["received_at"], p["body"], p["order_id"], p["asin"],
                     status, time.time()))
            added.append(mid)
        with _conn() as c:
            _state_set(c, "uidvalidity", uidvalidity)
            _state_set(c, "last_uid", max(new_uids))
            _state_set(c, "last_sync", time.time())
            day = time.strftime("%Y-%m-%d")
            _state_set(c, f"other:{day}", int(_state_get(c, f"other:{day}", "0") or 0) + other)
    finally:
        _safe_logout(m)
    return {"ok": True, "added": len(added), "other": other, "ids": added}


async def classify_pending(limit: int = 20) -> int:
    """给还没分类的邮件分类：买家消息先试 AI，拿不到合法结果用规则；平台通知只用规则。"""
    with _conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT id, kind, subject, body FROM mail_messages WHERE category='' ORDER BY received_at ASC, rowid ASC LIMIT ?",
            (limit,))]
    n = 0
    for r in rows:
        res, by = None, "rule"
        if r["kind"] == "buyer":
            res = await ai_classify(r["subject"], extract_buyer_message(r["body"]))
            by = "ai" if res else "rule"
        res = res or rule_classify(r["kind"], r["subject"], r["body"])
        with _conn() as c:
            c.execute("UPDATE mail_messages SET category=?, urgency=?, summary=?, classified_by=?,"
                      " status=CASE WHEN status='new' THEN 'classified' ELSE status END WHERE id=?",
                      (res["category"], res["urgency"], res["summary"], by, r["id"]))
        n += 1
    return n


# ── 查询 / 起草 / 发送 ──────────────────────────────────────────────────────

def list_messages(status: str = "", kind: str = "", limit: int = 100) -> List[Dict[str, Any]]:
    sql = "SELECT * FROM mail_messages WHERE 1=1"
    args: List[Any] = []
    if status == "open":
        sql += f" AND status IN ({','.join('?' * len(OPEN_STATUSES))})"
        args += list(OPEN_STATUSES)
    elif status:
        sql += " AND status=?"
        args.append(status)
    if kind:
        sql += " AND kind=?"
        args.append(kind)
    sql += " ORDER BY received_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    with _conn() as c:
        return [_row(r) for r in c.execute(sql, args)]


def get_message(mid: str) -> Optional[Dict[str, Any]]:
    with _conn() as c:
        r = c.execute("SELECT * FROM mail_messages WHERE id=?", (mid,)).fetchone()
    if not r:
        return None
    d = _row(r, with_body=True)
    d["buyer_text"] = extract_buyer_message(d["body"]) if d["kind"] == "buyer" else ""
    return d


def update_message(mid: str, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = {k: v for k, v in fields.items() if k in ("draft", "status", "category", "urgency")}
    if "status" in allowed and allowed["status"] not in ("ignored", "classified", "drafted", "done", "notice"):
        raise ValueError("不支持的状态")
    if allowed:
        sets = ", ".join(f"{k}=?" for k in allowed)
        with _conn() as c:
            c.execute(f"UPDATE mail_messages SET {sets} WHERE id=?", (*allowed.values(), mid))  # noqa: S608
    return get_message(mid)


def _knowledge_snippets(query: str, limit: int = 2) -> str:
    try:
        from app.services import ivyea_agent_service as agent
        rows = (agent.knowledge_search(query[:300], limit=limit) or {}).get("results") or []
    except Exception:  # noqa: BLE001 —— 知识库不在不影响起草
        return ""
    parts = []
    for r in rows[:limit]:
        body = next((str(r.get(k)) for k in ("summary", "snippet", "excerpt", "content", "text") if r.get(k)), "")
        if r.get("title") or body:
            parts.append(f"- {r.get('title') or ''}：{body[:400]}")
    return "\n".join(parts)


async def draft_reply(mid: str) -> Dict[str, Any]:
    msg = get_message(mid)
    if not msg:
        raise KeyError(mid)
    if msg["kind"] != "buyer":
        raise MailError("平台通知不用回复")
    from app.services import ai_synthesis_service as ai
    buyer = msg["buyer_text"] or msg["body"]
    refs = await asyncio.to_thread(_knowledge_snippets, f"{msg['category']} {buyer[:200]}")
    prompt = (
        "你是亚马逊卖家的客服。请给下面这封买家消息写一封回复。要求：\n"
        "1. 用买家消息所用的语言回复（英文消息回英文，德文回德文……）；\n"
        "2. 礼貌、简洁、具体，先回应买家的问题，再给出下一步；\n"
        "3. 遵守亚马逊买家沟通政策：不放外部链接、不要求好评或修改评价、不引导站外交易、不索要个人信息；\n"
        "4. 不承诺你不确定的事（具体退款金额、到货日期等用「我们会尽快核实」这类说法）；\n"
        "5. 只输出邮件正文，不要标题、不要解释、不要 markdown。\n\n"
        + (f"可参考的处理规范：\n{refs}\n\n" if refs else "")
        + f"订单号：{msg['order_id'] or '未知'}\n类别：{msg['category'] or '未分类'}\n"
        f"标题：{msg['subject']}\n买家消息：\n{buyer[:4000]}"
    )
    text = await asyncio.wait_for(ai.generate_text(prompt, inject_retrieval=False), timeout=120)
    text = re.sub(r"\[K\d+\]", "", text or "").strip()
    with _conn() as c:
        c.execute("UPDATE mail_messages SET draft=?, drafted_at=?,"
                  " status=CASE WHEN status IN ('new','classified') THEN 'drafted' ELSE status END WHERE id=?",
                  (text, time.time(), mid))
    return get_message(mid) or {}


def send_reply(mid: str, text: str, actor: str = "") -> Dict[str, Any]:
    """经 SMTP 发出回复。同步阻塞，调用方放线程里跑。只有人点「发送」才会走到这里。"""
    msg = get_message(mid)
    if not msg:
        raise KeyError(mid)
    if msg["kind"] != "buyer":
        raise MailError("平台通知不用回复")
    if msg["status"] == "replied":
        raise MailError("这封已经回复过了")
    body = (text or "").strip()
    if not body:
        raise MailError("回复内容是空的")
    cfg = _cfg()
    out = EmailMessage()
    out["From"] = str(cfg["mail_address"]).strip()
    out["To"] = msg["reply_to"] or msg["from_addr"]
    subj = msg["subject"] or ""
    out["Subject"] = subj if subj.lower().startswith("re:") else f"Re: {subj}"
    if msg["message_id"]:
        out["In-Reply-To"] = msg["message_id"]
        out["References"] = msg["message_id"]
    out["Date"] = email.utils.formatdate(localtime=True)
    out["Message-ID"] = email.utils.make_msgid()
    out.set_content(body)
    s = _smtp_login(cfg)
    try:
        s.send_message(out)
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001 —— 信已经发出去了，断开失败不算失败
            logger.debug("SMTP 退出失败（旁路）", exc_info=True)
    with _conn() as c:
        c.execute("UPDATE mail_messages SET status='replied', draft=?, replied_at=?, replied_by=? WHERE id=?",
                  (body, time.time(), actor, mid))
    from app.core import audit
    audit.record("mail", "send", target=f"{mid}：{subj[:80]}", detail={"to": out["To"], "order_id": msg["order_id"]})
    return get_message(mid) or {}


def stats(days: int = 7) -> Dict[str, Any]:
    """售后线的漏斗：来信 → 已分类 → 待回复 → 已回复（近 N 天，只算买家消息）。"""
    since = time.time() - days * 86400
    with _conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT status, category, urgency, received_at FROM mail_messages WHERE kind='buyer' AND received_at>=?",
            (since,))]
        last_sync = float(_state_get(c, "last_sync", "0") or 0)
        notices = c.execute("SELECT COUNT(*) FROM mail_messages WHERE kind='notice' AND status='notice'"
                            " AND urgency='high'").fetchone()[0]
    now = time.time()
    open_rows = [r for r in rows if r["status"] in OPEN_STATUSES]
    return {
        "received": len(rows),
        "classified": sum(1 for r in rows if r["category"]),
        "open": len(open_rows),
        "overdue_soon": sum(1 for r in open_rows if r["received_at"] + REPLY_WINDOW_S - now < 6 * 3600),
        "replied": sum(1 for r in rows if r["status"] == "replied"),
        "notices_high": int(notices or 0),
        "last_sync": last_sync,
    }


# ── 后台 ────────────────────────────────────────────────────────────────────

_last_error = {"text": "", "at": 0.0}


def last_error() -> Dict[str, Any]:
    return dict(_last_error)


async def run_once() -> Dict[str, Any]:
    cfg = _cfg()
    if not (is_configured(cfg) and cfg.get("mail_enabled")):
        return {"ok": False, "skipped": "disabled"}
    try:
        res = await asyncio.to_thread(sync_once, cfg)
        _last_error.update(text="", at=0.0)
    except Exception as exc:  # noqa: BLE001
        _last_error.update(text=str(exc)[:300], at=time.time())
        logger.warning("收信失败：%s", exc)
        return {"ok": False, "error": str(exc)}
    try:
        await classify_pending()
    except Exception:  # noqa: BLE001
        logger.warning("买家来信分类失败", exc_info=True)
    if cfg.get("mail_auto_draft"):
        for r in list_messages(status="classified", kind="buyer", limit=10):
            try:
                await draft_reply(r["id"])
            except Exception:  # noqa: BLE001
                logger.info("自动起草失败：%s", r["id"], exc_info=True)
    return res


async def scheduler_loop() -> None:
    """按 mail_poll_minutes 收信。没配邮箱 / 没开时每分钟看一眼配置，不出网。"""
    await asyncio.sleep(20)
    while True:
        cfg = _cfg()
        minutes = max(2, int(cfg.get("mail_poll_minutes") or 5))
        if is_configured(cfg) and cfg.get("mail_enabled"):
            await run_once()
            await asyncio.sleep(minutes * 60)
        else:
            await asyncio.sleep(60)
