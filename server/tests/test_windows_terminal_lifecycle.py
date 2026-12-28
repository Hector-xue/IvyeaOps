"""The Windows terminal must release ConPTY and use the normal child environment."""
import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import Mock

from app.services import terminal_live_manager as terminal


def test_windows_shutdown_and_secret_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(terminal, "_WINDOWS", True)
    monkeypatch.setattr(terminal.svc, "DB_PATH", tmp_path / "state.db")
    monkeypatch.setenv("IVYEA_OPS_SECRET", "synthetic-only")
    monkeypatch.delenv("IVYEA_OPS_CHILD_ENV_ALLOW", raising=False)
    child = Mock()
    child.isalive.return_value = True
    spawn = Mock(return_value=child)
    monkeypatch.setitem(sys.modules, "winpty", SimpleNamespace(PtyProcess=SimpleNamespace(spawn=spawn)))

    async def lifecycle():
        manager = terminal.TerminalLiveManager()
        manager.start_background_tasks()
        tasks = manager._idle_sweep_task, manager._snapshot_task
        sid = terminal.svc.create_session(user_id="test", title="Synthetic", workdir=str(tmp_path))["id"]
        term = await manager.start(sid, shell=sys.executable, workdir=str(tmp_path))
        child.read.return_value = ""
        await manager.shutdown()
        assert term.reader_task.done() and term.closed and not manager._pool
        child.terminate.assert_called_once_with(force=True)
        assert all(t.cancelled() for t in tasks)
        assert terminal.svc.get_session(sid)["status"] == "closed"
        assert "IVYEA_OPS_SECRET" not in spawn.call_args.kwargs["env"]

    asyncio.run(lifecycle())
