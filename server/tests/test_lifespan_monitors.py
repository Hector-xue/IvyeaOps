"""Exercise both monitor lifetimes with private startup state in a short-lived interpreter."""
from pathlib import Path
import os
import subprocess
import sys


def test_two_app_lifetimes_release_bot_watchers(tmp_path):
    source = Path(__file__).resolve().parents[1]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LD_LIBRARY_PATH") if k in os.environ}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), IVYEA_OPS_ROOT=str(tmp_path),
               IVYEA_OPS_DATA_DIR=str(tmp_path / "data"), HERMES_HOME=str(tmp_path / "hermes"),
               IVYEA_AGENT_AUTO_START="0", IVYEA_OPS_LOG_FILE="0", IVYEA_OPS_SKIP_STARTUP_TASKS="0")
    code = """
import asyncio,sys
sys.path.insert(0,sys.argv[1])
import dotenv
dotenv.load_dotenv=lambda *a, **kw:False

def offline(event,args):
    if event in ('subprocess.Popen','socket.connect','socket.getaddrinfo','os.system','os.posix_spawn'):
        raise PermissionError("offline")

# Windows creates a loopback socket pair for the event loop itself.
loop=asyncio.new_event_loop()
asyncio.set_event_loop(loop)
sys.addaudithook(offline)
from app.main import app
from app.services import ivyea_agent_service
from app.services.bots import ci, resume, state
ivyea_agent_service.ensure_available=lambda: {'available':False}

async def test():
    codes={ci.loop.__code__, resume.loop.__code__}
    for fail in (False, True):
        try:
            async with app.router.lifespan_context(app):
                await asyncio.sleep(.05)
                tasks=[t for t in state.bg if t.get_coro().cr_code in codes]
                assert len(tasks)==2 and all(not t.done() for t in tasks)
                if fail:
                    raise ValueError("synthetic shutdown")
        except ValueError as e:
            assert fail and str(e)=="synthetic shutdown"
        assert all(t.done() and t not in state.bg for t in tasks)

try:
    loop.run_until_complete(test())
finally:
    loop.close()
"""
    p = subprocess.run([sys.executable, "-IB", "-c", code, str(source)], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=55)
    assert p.returncode == 0, p.stderr[-1600:]
