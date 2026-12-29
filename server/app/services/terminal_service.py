"""终端子系统的业务层：bash 历史、上传图片落盘、实时会话的增删查、旧版 ttyd 的启停。

原来写在 routers/terminal.py 里（含建表语句），2026-12-08 解耦整改拆出，见 ADR-0062。
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional
from pydantic import BaseModel
from app.core.config import settings
from app.core.errors import ServiceError
from app.services import terminal_live_service as live_svc
from app.services.terminal_live_manager import manager as live_manager

_WINDOWS = sys.platform == "win32"
logger = logging.getLogger(__name__)

_DB_PATH = settings.data_dir / "terminal_history.sqlite3"
_UPLOAD_DIR = Path.home() / "saved-images"
_LEGACY_TTYD_SERVICE = "ttyd"


def _legacy_ttyd_url() -> str:
    """User-configurable URL for the external ttyd window. Empty until set."""
    from app.core import hub_settings as _hs
    return (_hs.get("terminal_url") or "").strip()


def _ttyd_command(args: list[str], **options) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, **options)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ServiceError(503, "无法确认主终端服务状态，请检查系统服务和权限后刷新") from exc


def _legacy_ttyd_status() -> dict:
    active = _ttyd_command(
        ["systemctl", "is-active", f"{_LEGACY_TTYD_SERVICE}.service"],
        timeout=5,
    )
    show = _ttyd_command(
        ["systemctl", "show", f"{_LEGACY_TTYD_SERVICE}.service", "--property=ActiveState", "--property=SubState"],
        timeout=5,
    )
    active_state = active.stdout.strip()
    substate = "unknown"
    if show.returncode == 0:
        for line in show.stdout.splitlines():
            if line.startswith("ActiveState="):
                active_state = line.split("=", 1)[1].strip() or active_state
            elif line.startswith("SubState="):
                substate = line.split("=", 1)[1].strip() or substate
    if active_state not in {"active", "inactive", "failed"}:
        raise ServiceError(503, "主终端服务状态尚未确定，请稍后刷新")
    return {
        "service": _LEGACY_TTYD_SERVICE,
        "active": active_state == "active",
        "status": active_state,
        "substate": substate,
        "url": _legacy_ttyd_url(),
    }


def _legacy_ttyd_action(action: str) -> dict:
    _ttyd_command(
        ["systemctl", action, f"{_LEGACY_TTYD_SERVICE}.service"],
        timeout=10,
        check=True,
    )
    return _legacy_ttyd_status()


# ---------------------------------------------------------------------------
# Sensitive-data redaction
# ---------------------------------------------------------------------------
# Applied to every captured session before persistence. Patterns target
# common credential shapes; tune as needed. Unmatched data passes through
# untouched.
_REDACTIONS: list[tuple[re.Pattern[str], object]] = [
    # Multi-line PEM-style private keys (capture the whole block).
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # AWS access key id.
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_AK]"),
    # GitHub fine-grained / classic PAT.
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    # OpenAI-style secret keys (sk-…).
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_SK]"),
    # Generic Bearer tokens in Authorization-style headers.
    (
        re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}"),
        "Bearer [REDACTED]",
    ),
    # JWT (three base64url segments).
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
    # key=value / key: value where key looks credential-ish.
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|auth)\b"
            r"(\s*[:=]\s*)"
            r"(['\"]?)([^\s'\"`,;]{6,})\3"
        ),
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]{m.group(3)}",
    ),
    # Mainland China mobile phone numbers (11-digit, starting 1[3-9]).
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[REDACTED_PHONE]"),
    # Mainland China resident ID (18 digits, last may be X).
    (re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"), "[REDACTED_IDCARD]"),
]


def _sanitize(text: str) -> str:
    """Redact common credential / PII patterns from captured terminal text."""
    if not text:
        return text
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'tmux'
        )
    """)
    conn.commit()
    return conn


def _capture_tmux() -> Optional[str]:
    """Capture current tmux pane scrollback."""
    try:
        result = subprocess.run(
            ["tmux", "capture-pane", "-t", "main", "-p", "-S", "-3000"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    except Exception:
        logger.debug("subprocess.run 失败（旁路，已忽略）", exc_info=True)
    return None


def _content_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest()


# Strip ANSI CSI / OSC / SGR sequences. tmux capture-pane -p shouldn't emit them
# (it gives plain text), but we strip anyway as a safety net for cases where the
# pane has raw escape bytes in its scrollback.
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
# Zero-width / bidi / variation selectors that flicker in rendered TUI output
# (progress spinners, frame chars) without changing meaning. Covers:
#   U+200B-200F  zero-width / bidi marks
#   U+202A-202E  bidi embedding overrides
#   U+2060-206F  word joiners / invisible separators
#   U+FE00-FE0F  variation selectors
_INVISIBLE_RE = re.compile(
    "[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFE00-\uFE0F]"
)


def _normalize_for_dedup(text: str) -> str:
    """Reduce a pane capture to its "meaningful" content for change detection.

    Two snapshots that differ only by:
      - cursor position / blink
      - trailing whitespace on lines
      - empty trailing lines
      - inline ANSI color codes
      - zero-width characters
    will normalize to the same string. The normalized form is used ONLY for
    SHA1 dedup; the raw content is still what gets stored, so viewing isn't
    affected.
    """
    if not text:
        return ""
    s = _ANSI_RE.sub("", text)
    s = _INVISIBLE_RE.sub("", s)
    # Per-line right-strip, then drop empty trailing lines.
    lines = [ln.rstrip() for ln in s.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


# Skip writing a snapshot when the normalized payload is shorter than this.
# Bumped from 40 → 200 since each new snapshot is supposed to capture a
# meaningful chunk of activity, not just a prompt line.
_MIN_MEANINGFUL_CHARS = 200

# Cap for the merged "before" slot — 5 MB is enough for many hours of busy
# captures while keeping the SQLite row size bounded.
_LEGACY_BEFORE_MAX_BYTES = 5 * 1024 * 1024


def _do_capture(title: str = "", source: str = "manual") -> dict:
    """Capture the tmux 'main' pane into the 3-slot rolling window.

    Slots (encoded in the ``source`` column):
        snap_curr   – the latest capture
        snap_prev   – the one before (so users can diff current vs last)
        snap_before – everything older, merged into one growing blob with
                      timestamp dividers

    On each call:
        1. Old ``snap_prev`` gets folded into ``snap_before`` with a divider.
        2. Old ``snap_curr`` is re-tagged as ``snap_prev``.
        3. New content becomes the new ``snap_curr``.

    The ``source`` arg (kept for API compat) is ignored except for the
    "skip min-size on manual capture" rule.
    """
    content = _capture_tmux()
    if not content:
        return {"ok": False, "error": "无法捕获终端内容，tmux会话可能未运行"}

    content = _sanitize(content)
    normalized = _normalize_for_dedup(content)

    # Auto-captures of essentially-empty panes are dropped entirely.
    if source == "auto" and len(normalized) < _MIN_MEANINGFUL_CHARS:
        return {"ok": True, "skipped": True, "reason": "idle"}

    new_hash = _content_hash(normalized)
    ts = datetime.now().isoformat(timespec="seconds")

    db = _get_db()
    try:
        curr = db.execute(
            "SELECT id, ts, content FROM sessions WHERE source = 'snap_curr' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        # Dedup against the current slot — duplicate captures shouldn't
        # rotate prev/before out of the window.
        if curr is not None and _content_hash(_normalize_for_dedup(curr["content"])) == new_hash:
            return {"ok": True, "skipped": True, "reason": "unchanged", "last_id": curr["id"]}

        prev = db.execute(
            "SELECT id, ts, content FROM sessions WHERE source = 'snap_prev' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        before = db.execute(
            "SELECT id, content FROM sessions WHERE source = 'snap_before' ORDER BY id DESC LIMIT 1"
        ).fetchone()

        # 1. Fold old prev → before.
        if prev is not None:
            divider = f"\n\n──────── 快照 @ {prev['ts']} ────────\n\n"
            new_before_content = (before["content"] if before else "") + divider + prev["content"]
            if len(new_before_content) > _LEGACY_BEFORE_MAX_BYTES:
                new_before_content = (
                    "…（更早内容已超出 5MB 限制，已自动裁剪）…\n"
                    + new_before_content[-_LEGACY_BEFORE_MAX_BYTES:]
                )
            if before is not None:
                db.execute(
                    "UPDATE sessions SET content = ?, ts = ? WHERE id = ?",
                    (new_before_content, ts, before["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO sessions (ts, title, content, source) VALUES (?, ?, ?, 'snap_before')",
                    (ts, "之前（合并）", new_before_content),
                )
            db.execute("DELETE FROM sessions WHERE id = ?", (prev["id"],))

        # 2. Old curr → prev (just retag).
        if curr is not None:
            db.execute("UPDATE sessions SET source = 'snap_prev' WHERE id = ?", (curr["id"],))

        # 3. New content becomes curr.
        new_title = title or f"快照 {ts[:16].replace('T', ' ')}"
        cur = db.execute(
            "INSERT INTO sessions (ts, title, content, source) VALUES (?, ?, ?, 'snap_curr')",
            (ts, new_title, content),
        )
        db.commit()
        return {"ok": True, "id": cur.lastrowid, "ts": ts, "title": new_title, "role": "snap_curr"}
    finally:
        db.close()


def _legacy_clear_snapshots() -> int:
    db = _get_db()
    try:
        cur = db.execute(
            "DELETE FROM sessions WHERE source IN ('snap_curr','snap_prev','snap_before')"
        )
        db.commit()
        return cur.rowcount
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Background auto-capture task
# ---------------------------------------------------------------------------
# Owned by the FastAPI lifespan context (see app.main). Runs forever in the
# event loop, calling _do_capture() on a fixed interval. Dedup logic inside
# _do_capture means an idle terminal won't generate any new rows.
# ---------------------------------------------------------------------------
# Live multi-terminal sessions (new workbench implementation)
# ---------------------------------------------------------------------------
class TerminalCreateBody(BaseModel):
    title: str | None = None
    shell: str | None = None
    workdir: str | None = None


class TerminalPatchBody(BaseModel):
    title: str | None = None
    archived: bool | None = None
    workdir: str | None = None


def init_live_sessions() -> None:
    live_svc.init_db()
    live_manager.start_background_tasks()


async def shutdown_live_sessions() -> None:
    await live_manager.shutdown()


# ── 对外业务入口（路由用）──────────────────────────────────────────────────

async def get_bash_history(lines: int = 100):
    """Read recent bash history."""
    hist_file = Path.home() / ".bash_history"
    if not hist_file.exists():
        return {"lines": []}
    try:
        text = hist_file.read_text(errors="replace")
        all_lines = [l for l in text.splitlines() if l.strip()]
        return {"lines": all_lines[-lines:]}
    except Exception as e:
        return {"lines": [], "error": str(e)}


def list_live_sessions(user: str, archived: bool = False):
    live_svc.init_db()
    return {"sessions": live_svc.list_sessions(user_id=user, include_archived=archived)}


async def create_live_session(body: TerminalCreateBody, user: str):
    sess = live_svc.create_session(
        user_id=user,
        title=body.title,
        shell=body.shell,
        workdir=body.workdir,
    )
    await live_manager.start(sess["id"], shell=sess["shell"], workdir=sess.get("workdir"))
    return live_svc.get_session(sess["id"])


async def delete_live_session(session_id: str):
    if live_manager.is_live(session_id):
        await live_manager._kill(session_id, reason="delete")
    live_svc.delete_session(session_id)
    return {"ok": True}


async def close_live_session(session_id: str):
    await live_manager._kill(session_id, reason="manual")
    return {"ok": True}


def save_upload_image(filename: str, content: bytes) -> dict:
    """Save an uploaded image under ~/saved-images and return its server path."""
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = Path(filename or "img.png").suffix or ".png"
    # A single paste may contain several images with the same extension.
    # Reserve each destination exclusively, including across worker processes.
    with tempfile.NamedTemporaryFile(dir=_UPLOAD_DIR, prefix=f"upload_{ts}_", suffix=suffix, delete=False) as image:
        image.write(content)
    return {"ok": True, "path": image.name, "size": len(content)}
