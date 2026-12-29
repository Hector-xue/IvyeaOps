"""账号标识只在服务端比对。授权失效、切换账号都不删除业务快照。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import unquote

from app.core import secrets as credentials
from . import routing


def identity(source, session, *, include_expired=False):
    if not session:
        return ""
    try:
        cookies = json.loads(session)["storage"]["cookies"]

        now = time.time()

        def value(host, key):
            # 同名的上级域 Cookie 也会随请求发送。歧义、过期、分区值都不能证明身份。
            active = [c for c in cookies if c["name"] == key
                      and c.get("domain", "").lower() in {host, "." + host, "." + host.split(".", 1)[1]}
                      and (include_expired or c.get("expires", -1) == -1 or c["expires"] > now)]
            # 保持已验证的主机范围。父域单独存在时，不能据此绑定旧账号。
            if (not any(c["domain"].lower().lstrip(".") == host for c in active)
                    or any(c.get("partitionKey") for c in active)):
                return ""
            values = {c["value"] for c in active}
            return values.pop() if len(values) == 1 else ""

        if source == routing.LX:
            parts = [value("erp.lingxing.com", k) for k in ("company_id", "uid")]
            if not all(v.isdecimal() and int(v) > 0 for v in parts):
                return ""
        elif source == "web:sellersprite":
            raw = unquote(value("www.sellersprite.com", "rank-login-user-info")).strip('"')
            info = json.loads(base64.urlsafe_b64decode(raw + "==="))
            account = info["account"].strip()
            if not account or "*" in account:
                return ""
            parts = [account]
        else:
            return ""
        return hmac.digest(credentials.master_key(), json.dumps([source, *parts]).encode(), hashlib.sha256).hex()
    except (ValueError, TypeError, KeyError, AttributeError):
        return ""


def remember(c, source, rev):
    row = c.execute("SELECT session FROM browser_grants WHERE source=? AND rev=?", (source, rev)).fetchone()
    if row:
        old = credentials.decrypt(row[0])
        key = identity(source, old)
        if key:
            c.execute("INSERT OR IGNORE INTO web_accounts(source,identity,rev) VALUES(?,?,?)", (source, key, rev))
        return old


def switch(c, source, previous, encrypted):
    remember(c, source, previous)
    current = credentials.decrypt(encrypted) if encrypted else ""
    key = identity(source, current)
    # 相同偏好或工具路径不能证明两次授权是同一账号。无法核实时使用新分区。
    rev = secrets.token_hex(8)
    if key:
        c.execute("INSERT OR IGNORE INTO web_accounts(source,identity,rev) VALUES(?,?,?)", (source, key, rev))
        rev = c.execute("SELECT rev FROM web_accounts WHERE source=? AND identity=?", (source, key)).fetchone()[0]

    # 先取消旧浏览器操作。工作单、日表和复核记录本身已按 rev 存储。
    c.execute("""UPDATE web_refresh SET status='queued',run='',detail='登录已更新，等待继续'
                 WHERE source=? AND status='running'""", (source,))
    if previous == rev:
        return rev
    # 这些老表以站点或范围为唯一键，切换账号时暂存非活跃配置，原子替换。
    tables = ["web_refresh"]
    if source == "web:sellersprite":
        tables += ["web_market", "web_refresh_request"]
    saved = {}
    for table in tables:
        saved[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table} WHERE rev=?", (previous,))]
        c.execute(f"DELETE FROM {table} WHERE rev=?", (previous,))
    if any(saved.values()):
        # 无法可靠识别的旧账号只留档，绝不自动绑定给新登录。
        c.execute("INSERT OR IGNORE INTO web_accounts VALUES(?,?,?,?)",
                  (source, "archive-" + previous, previous, "{}"))
        c.execute("UPDATE web_accounts SET saved=? WHERE rev=?", (json.dumps(saved), previous))
    record = c.execute("SELECT saved FROM web_accounts WHERE rev=?", (rev,)).fetchone()
    if record:
        data = json.loads(record[0])
        for table in tables:
            columns = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            for row in data.get(table, []):
                if row["rev"] == rev:
                    c.execute(f"INSERT INTO {table} VALUES({','.join('?' * len(columns))})",
                              [row.get(k) for k in columns])
        c.execute("UPDATE web_accounts SET saved='{}' WHERE rev=?", (rev,))
    return rev
