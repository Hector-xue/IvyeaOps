"""Exercise POSIX readers on a private PTY pair. No shell and no operating system commands."""
import asyncio
import os
from pathlib import Path

import pytest

from app.services import pty_manager as pty, terminal_live_manager as terminal


class Finished:
    returncode = 0

    def terminate(self):
        raise ProcessLookupError

    async def wait(self):
        return self.returncode


async def exercise(live, split):
    service = terminal.svc if live else pty.svc
    manager = terminal.TerminalLiveManager() if live else pty.PtyManager()
    context = {"user_id": "test", "title": "Synthetic", "workdir": str(Path.home())}
    if live:
        sid = service.create_session(**context)["id"]
    else:
        sid = service.create_session(**context, agent_id="claude", model=None)["id"]
    reader, peer = os.openpty()
    if live:
        state = terminal.LiveTerminal(sid, Finished(), reader, "test", str(Path.home()))
    else:
        state = pty.PtySession(sid, "claude", None, str(Path.home()), Finished(), reader)
    manager._pool[sid] = state
    channel = asyncio.Queue()
    state.subscribers.add(channel)
    task = asyncio.create_task(manager._read_loop(state))
    raw = "QA 预算 0 EUR".encode()
    try:
        if split:
            state.last_flush = 0
            os.write(peer, raw[:4])
            for _ in range(80):
                await asyncio.sleep(.01)
                if len(state.ring) == 4:
                    break
            assert bytes(state.ring) == raw[:4]
            os.write(peer, raw[4:] + b"\n")
        else:
            os.write(peer, raw + b"\n")
        for _ in range(80):
            await asyncio.sleep(.01)
            if raw in state.ring:
                break
    finally:
        os.close(peer)
        await asyncio.wait_for(task, timeout=5)
    assert state.iters_since_progress < 10
    assert sid not in manager._pool and state.closed
    assert raw in bytes(state.ring)
    events = []
    while not channel.empty():
        events.append(channel.get_nowait())
    assert events[-1] == {"type": "exit", "code": 0}
    emitted = "".join(e["data"] for e in events if e["type"] == "output")
    history = service.list_history(sid) if live else service.list_messages(sid)
    saved = "".join(r["content"] for r in history)
    assert service.get_session(sid)["status"] == ("closed" if live else "dormant")
    assert raw.decode() in emitted and raw.decode() in saved, (emitted, saved)


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("split", [False, True])
def test_real_readers(tmp_path, monkeypatch, live, split):
    from app.core.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(terminal.svc if live else pty.svc, "DB_PATH", tmp_path / "history.sqlite3")
    if os.name == "nt":
        asyncio.run(windows_reader(tmp_path, code=0, split=split) if live else windows_agent(tmp_path, fail=split))
    else:
        asyncio.run(exercise(live, split))


@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("force", [False, True])
def test_manual_close_reaps_reader_before_releasing_fd(tmp_path, monkeypatch, live, force):
    """Closing a quiet PTY must drain its reader, even when the process ignores TERM."""
    from app.core.config import settings

    service = terminal.svc if live else pty.svc
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(service, "DB_PATH", tmp_path / "history.sqlite3")

    if os.name == "nt":
        if not live:
            asyncio.run(windows_agent(tmp_path, fail=force))
        monkeypatch.setattr(terminal.svc, "DB_PATH", tmp_path / "terminal.sqlite3")
        asyncio.run(windows_reader(tmp_path, code=-1, stop="shutdown" if force else "manual"))
        return

    class Child:
        returncode = None
        kills = 0
        terms = 0

        def terminate(self):
            self.terms += 1

        def kill(self):
            self.kills += 1

        async def wait(self):
            if force and not self.kills:
                raise asyncio.TimeoutError
            self.returncode = -9 if force else -15
            return self.returncode

    async def close():
        manager = terminal.TerminalLiveManager() if live else pty.PtyManager()
        info = {"user_id": "test", "title": "Synthetic", "workdir": str(tmp_path)}
        if not live:
            info.update(agent_id="claude", model=None)
        sid = service.create_session(**info)["id"]
        reader, peer = os.openpty()
        proc = Child()
        state = (terminal.LiveTerminal(sid, proc, reader, "test", str(tmp_path)) if live
                 else pty.PtySession(sid, "claude", None, str(tmp_path), proc, reader))
        manager._pool[sid] = state
        queue = asyncio.Queue()
        state.subscribers.add(queue)
        state.reader_task = asyncio.create_task(manager._read_loop(state))
        try:
            state.last_flush = float("inf")
            os.write(peer, b"final buffered sample\n")
            for _ in range(100):
                await asyncio.sleep(.01)
                if state.pending_persist:
                    break
            assert state.pending_persist
            await asyncio.wait_for(asyncio.gather(
                manager._kill(sid, reason="manual"), manager._kill(sid, reason="manual")
            ), timeout=2)
            assert state.reader_task.done()
            assert not state.pending_persist and sid not in manager._pool
            assert (proc.terms, proc.kills, proc.returncode) == (1, int(force), -9 if force else -15)
            records = service.list_history(sid) if live else service.list_messages(sid)
            assert sum("final buffered sample" in r["content"] for r in records) == 1
            events = []
            while not queue.empty():
                events.append(queue.get_nowait()["type"])
            assert events == ["output", "exit"]
        finally:
            os.close(peer)
            if not state.reader_task.done():
                state.reader_task.cancel()
                await asyncio.gather(state.reader_task, return_exceptions=True)

    asyncio.run(close())


@pytest.mark.parametrize("live", [True, False])
def test_reconnect_during_close_does_not_replace_session(tmp_path, monkeypatch, live):
    async def reconnect():
        manager = terminal.TerminalLiveManager() if live else pty.PtyManager()
        sid = "synthetic-close"
        state = (terminal.LiveTerminal(sid, Finished(), -1, "test", str(tmp_path)) if live
                 else pty.PtySession(sid, "claude", None, str(tmp_path), Finished(), -1))
        manager._pool[sid] = state
        state.closed = True

        async def no_spawn():
            pytest.fail("closing session must not start another process")

        monkeypatch.setattr(manager, "_evict_if_needed", no_spawn)
        expected = "one-shot" if os.name == "nt" and not live else "正在关闭"
        with pytest.raises(RuntimeError, match=expected):
            if live:
                await manager.start(sid, shell="test", workdir=str(tmp_path))
            else:
                await manager.start(sid, agent_id="claude", model=None, workdir=str(tmp_path))
        assert manager._pool[sid] is state

    asyncio.run(reconnect())


async def windows_reader(root, *, code, split=False, stop=None):
    """Use the installed ConPTY transport. Keep child lifetime bounded on a failed assertion."""
    import sys
    import winpty
    from app.core.proc import child_env

    sid = terminal.svc.create_session(user_id="test", title="Synthetic", workdir=str(root))["id"]
    manager = terminal.TerminalLiveManager()
    script = root / "terminal_fixture.py"
    script.write_text(
        "import sys, time\n"
        "print('QA ', end='', flush=True)\n"
        + ("time.sleep(.15)\n" if split else "")
        + "print('预算 0 EUR', flush=True)\n"
        + ("time.sleep(20)\n" if stop else "")
        + f"sys.exit({code})\n", encoding="utf-8")
    child = winpty.PtyProcess.spawn([sys.executable, "-IB", str(script)], cwd=str(root), env=child_env())
    state = terminal.LiveTerminal(sid, None, -1, "fixture", str(root), winpty=child)
    manager._pool[sid] = state
    queue = asyncio.Queue()
    state.subscribers.add(queue)
    state.last_flush = float("inf")
    state.reader_task = asyncio.create_task(manager._read_loop_win(state))
    try:
        if stop:
            for _ in range(400):
                if b"0 EUR" in state.pending_persist:
                    break
                await asyncio.sleep(.02)
            assert b"0 EUR" in state.pending_persist
            if stop == "shutdown":
                await manager.shutdown()
            else:
                await asyncio.gather(*(manager._kill(sid, reason=stop) for _ in range(2)))
            assert state.reader_task.done()
        else:
            await asyncio.wait_for(state.reader_task, timeout=15)
        assert state.closed and sid not in manager._pool and not state.pending_persist
        assert not child.isalive()
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())
        exits = [e for e in events if e["type"] == "exit"]
        assert len(exits) == 1 and exits[0] == events[-1] and exits[0]["code"] == code
        if stop:
            assert exits[0]["reason"] == stop
        assert "预算" in "".join(e.get("data", "") for e in events)
        assert sum("0 EUR" in r["content"] for r in terminal.svc.list_history(sid)) == 1
        assert terminal.svc.get_session(sid)["status"] == "closed"
    finally:
        if child.isalive():
            child.terminate(force=True)
        if not state.reader_task.done():
            state.reader_task.cancel()
            await asyncio.gather(state.reader_task, return_exceptions=True)


async def windows_agent(root, *, fail):
    """Agent PTY is explicitly unsupported. Exercise its real one-shot fallback."""
    import sys
    from app.services.agent_backends.custom_cli import Spec, CustomCliBackend
    from app.services.agent_backends.protocol import AgentError

    manager = pty.PtyManager()
    with pytest.raises(RuntimeError, match="one-shot"):
        await manager.start("synthetic", agent_id="test", model=None, workdir=str(root))
    assert not manager._pool
    code = "import sys;print(sys.argv[1]);sys.exit(" + ("7" if fail else "0") + ")"
    backend = CustomCliBackend(Spec("fixture", "Fixture", sys.executable,
                                   ("-IB", "-X", "utf8", "-c", code, "{prompt}")))
    call = backend._run("QA 预算 0 EUR", cwd=str(root), write=False, timeout=15)
    if fail:
        with pytest.raises(AgentError, match="退出码 7"):
            await call
    else:
        assert await call == "QA 预算 0 EUR"
