"""History v2. Keep the old SQLite handle alive across process start and upgrade."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import sqlite3
import subprocess
import sys

import pytest

from app.services import report_history as history


@pytest.mark.parametrize("table", ["playbook_history", "market_history"])
def test_old_connection_and_delayed_worker(tmp_path, table):
    path = tmp_path / "users" / "101" / (table + ".sqlite3")
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path, isolation_level=None)) as old:
        old.execute(f"CREATE TABLE {table}(id TEXT PRIMARY KEY,report TEXT)")
        sql = f"INSERT OR REPLACE INTO {table} VALUES(?,?)"
        old.execute(sql, ("saved", "original"))
        # Two processes starting over a live, prepared old statement.
        cmd = [sys.executable, "-B", "-c",
               "from pathlib import Path; import sys; from app.services.report_history import protect_existing;"
               "protect_existing(Path(sys.argv[1]))", str(tmp_path)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(subprocess.call, [cmd, cmd])) == [0, 0]
        for key in ("saved", "new"):
            with pytest.raises(sqlite3.OperationalError, match="ivyea_history_v2"):
                old.execute(sql, (key, "stale"))
        with pytest.raises(sqlite3.OperationalError, match="ivyea_history_v2"):
            old.execute(f"DELETE FROM {table}")
        assert old.execute(f"SELECT * FROM {table}").fetchall() == [("saved", "original")]
        assert old.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        old.execute("DROP TABLE history_receipts")
        with pytest.raises(history.HistoryUnavailable):
            history.protect_existing(path.parent)


def test_schema_fault_rolls_back_and_future_version_stops(tmp_path):
    path = tmp_path / "market_history.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE market_history(id TEXT PRIMARY KEY)")
        db.execute("CREATE TRIGGER ivyea_history_v2_market_history_UPDATE "
                   "BEFORE UPDATE ON market_history BEGIN SELECT 1; END")
        with pytest.raises(history.HistoryUnavailable):
            history.protect_existing(tmp_path)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='history_receipts'").fetchone()
        db.execute("DROP TRIGGER ivyea_history_v2_market_history_UPDATE")
        history.protect_existing(tmp_path)
        db.execute("PRAGMA user_version=3")
        with pytest.raises(history.HistoryUnavailable):
            history.protect_existing(tmp_path)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3


@pytest.mark.parametrize("version", [None, "ivyea-history-v1", "ivyea-history-v2"])
def test_delivery_protocol(tmp_path, version):
    import zipfile
    from pathlib import Path
    from app.services.setup_service import _check_history_protocol
    root = Path(__file__).resolve().parents[2]
    path = tmp_path / "package.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Ops/IvyeaOpsServer.exe", b"fixture")
        if version:
            zf.writestr("Ops/docs/history-writer.txt", version)
    with zipfile.ZipFile(path) as zf:
        if version == "ivyea-history-v2":
            assert (root / "docs/history-writer.txt").read_text().strip() == version
            _check_history_protocol(zf)
        else:
            with pytest.raises(RuntimeError, match="协议"):
                _check_history_protocol(zf)
    update = (root / "scripts/update-exe.ps1").read_text(encoding="utf-8-sig")
    assert update.index("ivyea-history-v2") < update.index("$proc.Kill()") < update.index("& robocopy")
    assert "taskkill" not in update.lower()
