"""多 agent 中心对话（routers/agent_hub → services/agent_hub_chat）冒烟测试。

2026-12-08 解耦整改把聊天流程从路由搬到服务层：服务层只产出 (事件名, 数据)，
SSE 编码留在路由。这里用真实子进程（echo）走一遍「一次性子进程」那条路，确认：
- 起不来之前的错误在开始流之前以 ServiceError 抛出（路由照常回 4xx）；
- 路由编码出的 SSE 帧与以前一致（event: 名\\ndata: JSON）；
- 用户消息和 agent 回复都落了库。
"""
from __future__ import annotations

import asyncio
import json
import shutil

import sys

import pytest

from app.core.errors import ServiceError
from app.routers import agent_hub as R
from app.services import agent_hub_chat as C
from app.services import agent_registry as registry
from app.services import agent_session_service as svc


@pytest.fixture()
def sid(monkeypatch, tmp_path):
    monkeypatch.setattr(svc, "DB_PATH", tmp_path / "agent_sessions.sqlite3")
    sess = svc.create_session(user_id="u", agent_id="fake", model=None, title="t", workdir=str(tmp_path))
    return sess["id"]


def _fake_agent(monkeypatch, argv):
    adef = registry.AgentDef(id="fake", display_name="Fake", bin_candidates=[], default_model=None, chat_args=[])
    monkeypatch.setattr(registry, "get_agent_def", lambda agent_id: adef)
    monkeypatch.setattr(registry, "build_argv", lambda *a, **k: (argv, {}))
    monkeypatch.setattr(C.compactor, "maybe_auto_compact", lambda *a, **k: None)


def _frames(raw: bytes) -> list[tuple[str, object]]:
    out = []
    for block in raw.decode("utf-8").split("\n\n"):
        if not block.strip():
            continue
        ev, data = block.split("\n", 1)
        out.append((ev.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


def test_oneshot_chat_streams_sse_and_persists(monkeypatch, sid):
    echo = shutil.which("echo")
    if not echo:
        pytest.skip("no echo binary")
    _fake_agent(monkeypatch, [echo, "你好，世界"])

    async def run() -> bytes:
        resp = await R.chat_message(sid, R.ChatBody(content="hi"), "u")
        assert resp.media_type == "text/event-stream"
        assert resp.headers["x-accel-buffering"] == "no"
        chunks = [c async for c in resp.body_iterator]
        return b"".join(c if isinstance(c, bytes) else c.encode() for c in chunks)

    frames = _frames(asyncio.run(run()))
    names = [n for n, _ in frames]
    assert names[0] == "user_message" and names[-1] == "done"
    assert "assistant_message" in names
    text = "".join(d["text"] for n, d in frames if n == "token")
    assert "你好，世界" in text

    msgs = svc.list_messages(sid)
    msgs = msgs.get("messages", msgs) if isinstance(msgs, dict) else msgs
    roles = [m["role"] for m in msgs]
    assert roles[:1] == ["user"] and "assistant" in roles


def test_missing_binary_fails_before_streaming(monkeypatch, sid):
    _fake_agent(monkeypatch, ["/nonexistent/agent-binary"])
    with pytest.raises(ServiceError) as e:
        asyncio.run(C.start_chat(sid, "hi", []))
    assert e.value.status_code == 400 and "不存在" in e.value.detail


def test_unknown_agent_is_400(monkeypatch, sid):
    def boom(agent_id):
        raise KeyError(agent_id)
    monkeypatch.setattr(registry, "get_agent_def", boom)
    with pytest.raises(ServiceError) as e:
        asyncio.run(C.start_chat(sid, "hi", []))
    assert e.value.status_code == 400


# ── 文件管理（services/agent_files）：护栏与原来逐字一致 ────────────────────────

def test_files_guard_prefixes():
    """护栏按字符串前缀拦 Linux 系统目录（与原路由逐字一致）。用 POSIX 路径对象直接测，各平台都能跑。"""
    from pathlib import PurePosixPath

    from app.services import agent_files as F
    for bad in ("/etc", "/proc/self", "/usr/bin", "/var/log/x"):
        with pytest.raises(ServiceError) as e:
            F._guard(PurePosixPath(bad))
        assert e.value.status_code == 403 and e.value.detail == "禁止访问系统目录"
    assert F._guard(PurePosixPath("/home/u/project")) == PurePosixPath("/home/u/project")


@pytest.mark.skipif(sys.platform != "linux", reason="护栏只列了 Linux 的目录布局（Windows 没有 /etc，macOS 的 /etc 解析成 /private/etc）")
def test_files_guard_blocks_listing_system_dirs():
    from app.services import agent_files as F
    for bad in ("/etc", "/proc/self", "/usr/bin"):
        with pytest.raises(ServiceError) as e:
            F.list_dir(bad)
        assert e.value.status_code == 403 and e.value.detail == "禁止访问系统目录"


def test_files_roundtrip(tmp_path):
    from app.services import agent_files as F
    assert F.mkdir(str(tmp_path), "d")["ok"]
    with pytest.raises(ServiceError) as e:
        F.mkdir(str(tmp_path), "d")
    assert e.value.status_code == 409
    for bad in ("../x", "a/b", "..", ""):
        with pytest.raises(ServiceError) as e:
            F.mkdir(str(tmp_path), bad)
        assert e.value.status_code == 400
    f = tmp_path / "d" / "a.txt"
    assert F.write_text(str(f), "中文")["size"] == len("中文".encode())
    assert F.read_text(str(f))["content"] == "中文"
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01")
    assert F.read_text(str(tmp_path / "bin.dat"))["binary"] is True
    assert F.rename(str(f), "b.txt")["path"].endswith("b.txt")
    names = [i["name"] for i in F.list_dir(str(tmp_path / "d"))["items"]]
    assert names == ["b.txt"]
    up = F.save_upload(str(tmp_path), "../../evil.txt", b"x")
    assert up["path"] == str(tmp_path / "evil.txt")
    assert F.delete(str(tmp_path / "d"))["ok"] and not (tmp_path / "d").exists()
