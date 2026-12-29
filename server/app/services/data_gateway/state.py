"""网关权限库。旧授权升级后保持仅查询页可以派发，工作台另行明确开启。"""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager

from app.core.config import settings
from app.core import risk_audit

_SCHEMA = """
CREATE TABLE IF NOT EXISTS web_history_grant(
 source TEXT PRIMARY KEY, rev TEXT NOT NULL, changed REAL NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS store_preferences(owner TEXT PRIMARY KEY, mode TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS web_accounts(
 source TEXT, identity TEXT, rev TEXT UNIQUE, saved TEXT DEFAULT '{}', PRIMARY KEY(source,identity));
CREATE TABLE IF NOT EXISTS web_retries(rev TEXT, scope TEXT, attempt INTEGER, retry_at REAL,
 PRIMARY KEY(rev,scope));
CREATE TABLE IF NOT EXISTS permissions(
 source TEXT PRIMARY KEY, enabled INTEGER, node TEXT, cap INTEGER, reason TEXT, changed REAL, actor TEXT,
 rev TEXT, next REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS dispatch(
 id TEXT PRIMARY KEY, source TEXT, node TEXT, started REAL, task TEXT, status TEXT, ended REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS monthly ON dispatch(source,started);
CREATE TABLE IF NOT EXISTS workbench(source TEXT PRIMARY KEY, rev TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS browser_grants(source TEXT PRIMARY KEY, rev TEXT NOT NULL, session TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shop_bridge(id INTEGER PRIMARY KEY, endpoint TEXT, token TEXT, rev TEXT);
CREATE TABLE IF NOT EXISTS web_refresh(
 scope TEXT, site TEXT, source TEXT, rev TEXT, enabled INTEGER DEFAULT 0, clock TEXT, zone TEXT,
 due REAL DEFAULT 0, status TEXT DEFAULT 'idle', run TEXT DEFAULT '', updated REAL DEFAULT 0,
 total INTEGER DEFAULT 0, done INTEGER DEFAULT 0, failed INTEGER DEFAULT 0, detail TEXT DEFAULT '',
 PRIMARY KEY(scope,site));
CREATE TABLE IF NOT EXISTS web_refresh_request(
 scope TEXT, site TEXT, rev TEXT, query TEXT, missing_only INTEGER NOT NULL,
 PRIMARY KEY(scope,site));
CREATE TABLE IF NOT EXISTS web_bi_days(
 rev TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(rev,day));
CREATE TABLE IF NOT EXISTS web_ad_reviews(
 rev TEXT, report TEXT, fingerprint TEXT, goal REAL, results TEXT, created REAL,
 PRIMARY KEY(rev,report,fingerprint,goal));
CREATE TABLE IF NOT EXISTS web_ad_tasks(
 id TEXT PRIMARY KEY, rev TEXT NOT NULL, signature TEXT NOT NULL, report TEXT, fingerprint TEXT,
 candidate TEXT NOT NULL, created REAL, updated REAL, actor TEXT, status TEXT, note TEXT DEFAULT '', native TEXT DEFAULT '',
 UNIQUE(rev,signature));
CREATE TABLE IF NOT EXISTS web_market(
 site TEXT PRIMARY KEY, rev TEXT, query TEXT, node TEXT DEFAULT '', fetched REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS web_market_choice(
 rev TEXT, site TEXT, term TEXT, path TEXT NOT NULL, PRIMARY KEY(rev,site,term));
"""


def path():
    return settings.data_dir / "members.sqlite3"


@contextmanager
def db(write=False):
    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(file), timeout=10)) as c, c:
        c.row_factory = sqlite3.Row
        if risk_audit.member_version(c) < risk_audit.MEMBER_SCHEMA_VERSION:
            c.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA +
                            f"PRAGMA user_version={risk_audit.MEMBER_SCHEMA_VERSION}; COMMIT;")
        if write:
            c.execute("BEGIN IMMEDIATE")
        yield c


BUILTIN = "workbench-browser"
SPRITE = "web:sellersprite"


def result_scope():
    """同账号重新授权可能沿用 rev。绑定变更时刻，忽略限流时间及正常会话续期。"""
    file = path()
    if not file.is_file():
        return [], []
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as c:
        c.execute("BEGIN")
        fields = {r[1] for r in c.execute("PRAGMA table_info(permissions)")}
        grants = (c.execute("SELECT source,enabled,rev,changed FROM permissions ORDER BY source").fetchall()
                  if {"source", "enabled", "rev", "changed"} <= fields else [])
        bridge = (c.execute("SELECT rev FROM shop_bridge ORDER BY rev").fetchall()
                  if any(r[1] == "rev" for r in c.execute("PRAGMA table_info(shop_bridge)")) else [])
        return grants, bridge


def permission_row(c, source):
    row = c.execute("SELECT * FROM permissions WHERE source=?", (source,)).fetchone()
    if not row:
        return {
            "source": source,
            "enabled": False,
            "node": "",
            "cap": None,
            "reason": "",
            "changed": 0,
            "next": 0,
            "rev": "",
            "actor": "",
            "on_demand": False,
        }
    manual = c.execute("SELECT 1 FROM workbench WHERE source=? AND rev=?", (source, row["rev"])).fetchone()
    return {**dict(row), "cap": None, "enabled": bool(row["enabled"]), "on_demand": bool(row["enabled"] and manual)}
