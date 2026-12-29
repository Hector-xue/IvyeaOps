"""买家来信（邮箱接入）。

钉住的是越界了用户也看不出来的那几条：
  * 只存亚马逊发来的邮件；其他邮件**只计数、不取正文、不落盘**；
  * 收信全程 BODY.PEEK —— 不会把用户邮箱里的邮件标成已读；
  * amazonses.com、fakeamazon.com 这类不算亚马逊；
  * 微软邮箱明说不支持，不让用户填完授权码再撞一个看不懂的报错；
  * 发信只有人点「发送」一个出口，回复带 In-Reply-To、发到中转地址，发过的不能再发；
  * 模型分类拿不到合法 JSON 时用规则兜底，不留「未分类」。
"""
from __future__ import annotations

import asyncio
import email.utils
import time
from email.message import EmailMessage

import pytest

from app.core import hub_settings as hs
from app.core import secret_env
from app.core.config import settings
from app.main import app  # noqa: F401 —— 先于 asyncio.run 导入（py3.9 模块级 Lock 的坑）
from app.services import mail_providers as mp
from app.services import mail_service as mail


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(secret_env, "get", lambda name, default="": default)
    # py3.9：别的测试文件 asyncio.run 之后当前线程没有事件循环了，而有几个模块在**首次导入**时
    # 建 asyncio.Lock（要 get_event_loop）。补一个，让这个文件和测试顺序无关。
    asyncio.set_event_loop(asyncio.new_event_loop())
    mail._last_error.update(text="", at=0.0)
    yield


# ── 服务商识别 ──────────────────────────────────────────────────────────────

def test_detect_known_domains():
    assert mp.detect("shop@qq.com")["imap_host"] == "imap.qq.com"
    d = mp.detect("a@163.com")
    assert d["smtp_host"] == "smtp.163.com" and d["smtp_port"] == 465 and d["hint"]
    assert mp.detect("x@gmail.com")["provider"] == "gmail"


def test_microsoft_is_refused_upfront():
    d = mp.detect("me@outlook.com")
    assert d["supported"] is False and "微软" in d["hint"]
    d = mp.detect("me@mycorp.com", mx=["mycorp-com.mail.protection.outlook.com"])
    assert d["supported"] is False


def test_detect_enterprise_by_mx():
    assert mp.detect("a@shop.cn", mx=["mxbiz1.qq.com", "mxbiz2.qq.com"])["provider"] == "exmail"
    assert mp.detect("a@shop.cn", mx=["mx3.qq.com"])["provider"] == "exmail"
    assert mp.detect("a@shop.cn", mx=["gmail-smtp-in.l.google.com"])["provider"] == "gmail"
    assert mp.detect("a@shop.cn", mx=["mx1.qiye.aliyun.com"])["provider"] == "qiyealiyun"
    unknown = mp.detect("a@shop.cn", mx=[])
    assert unknown["provider"] == "unknown" and unknown["supported"] and "高级" in unknown["hint"]


def test_resolve_manual_override_wins():
    srv = mp.resolve({"mail_address": "a@qq.com", "mail_imap_host": "imap.example.com", "mail_smtp_port": 587})
    assert srv["imap_host"] == "imap.example.com" and srv["imap_port"] == 993
    assert srv["smtp_host"] == "smtp.qq.com" and srv["smtp_port"] == 587 and srv["smtp_ssl"] is False
    # 端口留 0 = 用推断的（网易企业邮发信是 994）
    assert mp.resolve({"mail_address": "a@x.cn", "mail_smtp_port": 0}) is not None


# ── 亚马逊发件人 / 解析 / 规则分类 ──────────────────────────────────────────

@pytest.mark.parametrize("addr,ok", [
    ("abc123@marketplace.amazon.com", True),
    ("xyz@marketplace.amazon.co.uk", True),
    ("seller-notification@amazon.com", True),
    ("noreply@amazon.com.mx", True),
    ("donotreply@amazon.de", True),
    ("bounce@amazonses.com", False),
    ("hi@fakeamazon.com", False),
    ("amazon@gmail.com", False),
])
def test_is_amazon_sender(addr, ok):
    assert mail.is_amazon_sender(addr) is ok


def _raw(sender: str, subject: str, body: str, mid: str = "<m1@x>", reply_to: str = "") -> bytes:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "shop@qq.com"
    m["Subject"] = subject
    m["Message-ID"] = mid
    m["Date"] = email.utils.formatdate(time.time() - 3600)
    if reply_to:
        m["Reply-To"] = reply_to
    m.set_content(body)
    return bytes(m)


BUYER_BODY = """Order ID: 112-1234567-7654321
------------- Begin message -------------
Hi, the chair arrived broken. I want a refund.
------------- End message -------------
"""


def test_parse_buyer_message():
    p = mail.parse_message(_raw("Jane <abc@marketplace.amazon.com>", "Inquiry from Amazon customer", BUYER_BODY))
    assert p["kind"] == "buyer" and p["order_id"] == "112-1234567-7654321"
    assert mail.extract_buyer_message(p["body"]).startswith("Hi, the chair arrived broken")
    assert p["reply_to"] == "abc@marketplace.amazon.com"


def test_rule_classify():
    assert mail.rule_classify("buyer", "", "I will file an A-to-z claim")["category"] == "差评风险"
    assert mail.rule_classify("buyer", "", "where is my package, tracking?")["category"] == "物流"
    n = mail.rule_classify("notice", "Your account is at risk of deactivation", "")
    assert n["category"] == mail.NOTICE and n["urgency"] == "high"


# ── 收信（假 IMAP）──────────────────────────────────────────────────────────

class FakeImap:
    """够收信流程用的 IMAP：记下每一条 FETCH 命令，用来断言只取了该取的。"""

    def __init__(self, msgs: dict, support_from_search: bool = True):
        self.msgs = msgs            # uid -> raw bytes
        self.fetches: list = []
        self.support_from = support_from_search

    def select(self, box, readonly=False):
        assert readonly is True, "收信必须只读打开收件箱"
        return "OK", [str(len(self.msgs)).encode()]

    def response(self, code):
        return code, [b"777"]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            crit = " ".join(a for a in args if a)
            uids = sorted(self.msgs)
            if "UID" in crit:
                lo = int(crit.split("UID ")[1].split(":")[0])
                hit = [u for u in uids if u >= lo] or [uids[-1]]   # 真服务器 n:* 至少回最后一封
                uids = hit
            if "FROM" in crit:
                if not self.support_from:
                    return "NO", [b"SEARCH FROM not supported"]
                uids = [u for u in uids if b"amazon" in self.msgs[u].split(b"\n", 3)[0].lower()
                        or b"amazon" in self.msgs[u].lower().split(b"subject")[0]]
            return "OK", [" ".join(map(str, uids)).encode()]
        if cmd == "FETCH":
            spec = args[1]
            self.fetches.append(spec)
            assert "PEEK" in spec, "FETCH 必须用 BODY.PEEK，不能把邮件标成已读"
            out = []
            for u in [int(x) for x in args[0].split(",")]:
                raw = self.msgs[u]
                if "HEADER.FIELDS (FROM)" in spec:
                    frm = [ln for ln in raw.split(b"\n") if ln.lower().startswith(b"from:")][0]
                    out.append((f"{u} (UID {u} BODY[HEADER.FIELDS (FROM)] {{{len(frm)}}}".encode(), frm + b"\r\n\r\n"))
                else:
                    out.append((f"{u} (UID {u} RFC822.SIZE {len(raw)} BODY[] {{{len(raw)}}}".encode(), raw))
            return "OK", out
        raise AssertionError(cmd)

    def logout(self):
        return "BYE", []


def _configure():
    hs.save({"mail_address": "shop@qq.com", "mail_password": "authcode", "mail_enabled": True})


def test_sync_only_stores_amazon_and_counts_the_rest(monkeypatch):
    _configure()
    msgs = {
        1: _raw("Jane <a1@marketplace.amazon.com>", "Inquiry from Amazon customer", BUYER_BODY, "<b1@x>"),
        2: _raw("Boss <boss@mycorp.com>", "季度预算", "这是私人邮件，不该被读"),
        3: _raw("Amazon <seller-notification@amazon.com>", "Your listing was removed", "policy", "<n1@x>"),
        4: _raw("SES <x@amazonses.com>", "promo from amazon partner", "spam"),
    }
    fake = FakeImap(msgs)
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: fake)
    res = mail.sync_once()
    assert res["added"] == 2 and res["other"] == 2
    rows = mail.list_messages()
    assert {r["kind"] for r in rows} == {"buyer", "notice"}
    # 私人邮件、amazonses 的正文都没被取过
    full_fetches = [f for f in fake.fetches if "BODY.PEEK[]" in f]
    assert len(full_fetches) == 2
    # 第二轮：没有新邮件就什么都不做；来了新的只取新的
    assert mail.sync_once()["added"] == 0
    msgs[5] = _raw("Tom <a2@marketplace.amazon.com>", "Question", "where is my order", "<b2@x>")
    assert mail.sync_once()["added"] == 1


def test_sync_falls_back_when_server_rejects_from_search(monkeypatch):
    _configure()
    msgs = {
        1: _raw("Jane <a1@marketplace.amazon.com>", "Inquiry", BUYER_BODY, "<b1@x>"),
        2: _raw("Boss <boss@mycorp.com>", "私事", "私人邮件"),
    }
    fake = FakeImap(msgs, support_from_search=False)
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: fake)
    res = mail.sync_once()
    assert res["added"] == 1 and res["other"] == 1
    # 兜底时只看了发件人那一行；私人邮件的正文一样没取
    assert sum(1 for f in fake.fetches if "BODY.PEEK[]" in f) == 1


def test_classify_falls_back_to_rules(monkeypatch):
    _configure()
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: FakeImap({
        1: _raw("Jane <a1@marketplace.amazon.com>", "Inquiry", BUYER_BODY, "<b1@x>")}))
    mail.sync_once()
    from app.services import ai_synthesis_service as ai

    async def junk(prompt, **kw):
        return "好的，这是一封退货邮件"   # 不是 JSON

    monkeypatch.setattr(ai, "generate_text", junk)
    assert asyncio.run(mail.classify_pending()) == 1
    r = mail.list_messages()[0]
    assert r["category"] in mail.CATEGORIES and r["classified_by"] == "rule" and r["status"] == "classified"

    async def good(prompt, **kw):
        return '{"category":"产品问题","urgency":"high","summary":"椅子坏了要退款"}'

    monkeypatch.setattr(ai, "generate_text", good)
    with mail._conn() as c:
        c.execute("UPDATE mail_messages SET category=''")
    asyncio.run(mail.classify_pending())
    r = mail.list_messages()[0]
    assert (r["category"], r["urgency"], r["classified_by"]) == ("产品问题", "high", "ai")


# ── 起草 / 发送 ────────────────────────────────────────────────────────────

def _one_buyer(monkeypatch) -> str:
    _configure()
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: FakeImap({
        1: _raw("Jane <a1@marketplace.amazon.com>", "Inquiry from Amazon customer", BUYER_BODY, "<b1@x>")}))
    mail.sync_once()
    return mail.list_messages()[0]["id"]


def test_draft_strips_citation_markers(monkeypatch):
    mid = _one_buyer(monkeypatch)
    from app.services import ai_synthesis_service as ai

    async def gen(prompt, **kw):
        assert "外部链接" in prompt and "broken" in prompt
        return "Hi Jane, sorry to hear that [K1]. We will help."

    monkeypatch.setattr(ai, "generate_text", gen)
    monkeypatch.setattr(mail, "_knowledge_snippets", lambda q, limit=2: "")
    m = asyncio.run(mail.draft_reply(mid))
    assert m["status"] == "drafted" and "[K1]" not in m["draft"]


class FakeSmtp:
    sent: list = []

    def send_message(self, msg):
        FakeSmtp.sent.append(msg)

    def quit(self):
        pass


def test_send_reply_threads_and_only_once(monkeypatch):
    from app.core import audit
    audit.init_db()   # 临时 data 目录里先建审计表
    mid = _one_buyer(monkeypatch)
    FakeSmtp.sent = []
    monkeypatch.setattr(mail, "_smtp_login", lambda cfg: FakeSmtp())
    m = mail.send_reply(mid, "Hello Jane", actor="kefu@x")
    assert m["status"] == "replied" and m["replied_by"] == "kefu@x"
    out = FakeSmtp.sent[0]
    assert out["To"] == "a1@marketplace.amazon.com"
    assert out["In-Reply-To"] == "<b1@x>" and out["Subject"].startswith("Re: ")
    with pytest.raises(mail.MailError):
        mail.send_reply(mid, "again")
    assert audit.query(module="mail")[0]["action"] == "send"


def test_inbox_lists_unreplied_buyer_mail(monkeypatch):
    mid = _one_buyer(monkeypatch)
    from app.services import inbox_service as inbox
    items = inbox._mail()
    assert len(items) == 1 and items[0]["sticky"] and items[0]["link"] == f"/inbox?mail={mid}"
    assert "小时" in items[0]["body"]
    mail.update_message(mid, status="ignored")
    assert inbox._mail() == []


def test_connection_card(monkeypatch):
    from app.services import connections as conn
    monkeypatch.setattr(conn, "_state_path", lambda: settings.data_dir / "cs.json")
    assert asyncio.run(conn.check("mail"))["state"] == "off"
    _configure()
    monkeypatch.setattr(mail, "probe", lambda cfg, deep=False: {"ok": True, "inbox_total": 3, "amazon_30d": 2})
    it = asyncio.run(conn.check("mail", deep=True))
    assert it["state"] == "ok" and "shop@qq.com" in it["summary"] and "2 封" in it["detail"]

    def bad(cfg, deep=False):
        raise mail.MailError("登录失败（authentication failed）：LOGIN failed")

    monkeypatch.setattr(mail, "probe", bad)
    it = asyncio.run(conn.check("mail"))
    assert it["state"] == "error" and it["kind"] == "auth" and "授权码" in it["next"]


@pytest.mark.parametrize("failure", ["bad_headers", "missing_header", "body_error", "empty_body", "limit"])
def test_mail_cursor_retries_incomplete_page_and_counts_other_once(monkeypatch, failure):
    _configure()
    # Sparse UIDs, two private messages and three real matches in the same window.
    server = FakeImap({
        i: _raw("other@qa.invalid" if i in {2, 10} else "notice@amazon.com",
                "Notice", "synthetic", f"<{i}@qa.invalid>")
        for i in [1, 2, 4, 8, 10]
    })
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: server)
    monkeypatch.setattr(mail, "MAX_PER_SYNC", 2 if failure == "limit" else 60)
    original = server.uid

    def incomplete(cmd, *args):
        status, data = original(cmd, *args)
        if cmd == "FETCH":
            if "HEADER" in args[1]:
                if failure == "bad_headers":
                    return "NO", []
                if failure == "missing_header":
                    return status, data[1:]
            elif args[0] == "4":
                if failure == "body_error":
                    return "NO", []
                if failure == "empty_body":
                    return "OK", [None]
        return status, data

    def state():
        with mail._conn() as db:
            cursor = int(mail._state_get(db, "last_uid", "0"))
            other = int(mail._state_get(db, "other:" + time.strftime("%Y-%m-%d"), "0"))
            stored = sorted(int(r[0]) for r in db.execute("SELECT uid FROM mail_messages"))
        return cursor, other, stored

    monkeypatch.setattr(server, "uid", incomplete)
    if failure == "limit":
        assert mail.sync_once()["added"] == 2
        assert state() == (4, 1, [1, 4])
    else:
        with pytest.raises(mail.MailError):
            mail.sync_once()
        assert state()[0] < 4 and 8 not in state()[2]
    monkeypatch.setattr(server, "uid", original)
    assert mail.sync_once()["ok"]
    assert state() == (10, 2, [1, 4, 8])
    assert mail.sync_once()["added"] == 0
    assert state() == (10, 2, [1, 4, 8])
    assert sum("BODY.PEEK[]" in f for f in server.fetches) <= 5


def test_pending_classification_does_not_starve_older_buyer(monkeypatch):
    _configure()
    msgs = {1: _raw("buyer@marketplace.amazon.com", "Inquiry", BUYER_BODY, "<b1@x>")}
    inbox = FakeImap(msgs)
    monkeypatch.setattr(mail, "_imap_login", lambda cfg: inbox)
    assert mail.sync_once()["added"] == 1
    msgs.update({i: _raw("notice@amazon.com", "Notice", "event", f"<n{i}@x>") for i in range(2, 23)})
    assert mail.sync_once()["added"] == 21
    with mail._conn() as db:
        db.execute("UPDATE mail_messages SET received_at=1000 + uid")

    async def offline(*args):
        return None

    monkeypatch.setattr(mail, "ai_classify", offline)
    assert asyncio.run(mail.classify_pending()) == 20
    buyer, = mail.list_messages(kind="buyer")
    assert buyer["status"] == "classified" and buyer["category"]
    assert int(mail.list_messages()[0]["uid"]) == 22
    assert asyncio.run(mail.classify_pending()) == 2
    assert asyncio.run(mail.classify_pending()) == 0
    assert all(row["status"] == "notice" for row in mail.list_messages(kind="notice"))
