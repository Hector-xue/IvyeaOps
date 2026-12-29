"""EOF on PTY slave exit needs normal cleanup even when Linux reports EIO."""
import asyncio
import os
from unittest.mock import AsyncMock, Mock

from app.services import pty_manager as manager


def test_closed_slave_yields_exact_exit_once(tmp_path, monkeypatch):
    if os.name == "nt":
        from test_terminal_frames import windows_reader, terminal
        monkeypatch.setattr(terminal.svc, "DB_PATH", tmp_path / "terminal.sqlite3")
        asyncio.run(windows_reader(tmp_path, code=7))
        return
    monkeypatch.setattr(manager.svc, "DB_PATH", tmp_path / "sessions.sqlite3")
    sid = manager.svc.create_session(user_id="test", agent_id="claude", model=None,
                                     title="closed", workdir=str(tmp_path))["id"]

    async def close_peer():
        proc = Mock(returncode=7, wait=AsyncMock(return_value=7))
        master, slave = os.openpty()
        state = manager.PtySession(sid, "claude", None, str(tmp_path), proc, master)
        pool = manager.PtyManager()
        pool._pool[sid] = state
        output = asyncio.Queue()
        state.subscribers.add(output)
        os.close(slave)
        await asyncio.wait_for(pool._read_loop(state), 3)
        assert state.closed and sid not in pool._pool
        assert state.iters_since_progress < 10
        proc.terminate.assert_not_called()
        assert output.get_nowait() == {"type": "exit", "code": 7}
        assert output.empty()
        assert manager.svc.get_session(sid)["status"] == "dormant"

    asyncio.run(close_peer())
