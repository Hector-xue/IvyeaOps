"""Bot 补齐（ADR-0081）：代码类 worktree、定时 / Webhook 触发、飞书命令、视频档案的纯函数。

git 只在 tmp_path 下现建的仓库里跑，每条命令都显式 ``-C``，碰不到本仓库。
"""
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

import pytest

from app.services import video_digest as vd
from app.services.bots import gitwork, hooks, service, store, triggers
from app.services.bots.model import new_mission

OWNER = {"email": "alice@x", "id": 7, "role": "admin", "permissions": ["agents"]}
OTHER = {"email": "bob@x", "id": 8, "role": "user"}
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


@pytest.fixture(autouse=True)
def _clean():
    """每个用例前后清掉工作单和触发器（数据目录整场共用，留下「进行中」的会挡住别的测试建单）。"""
    import shutil

    def wipe():
        from app.services import schedules
        for d in store.root().iterdir():
            shutil.rmtree(d, ignore_errors=True)
        triggers._path().unlink(missing_ok=True)
        schedules.init_db()
        with schedules._conn() as c:
            c.execute("DELETE FROM scheduled_tasks WHERE target LIKE 'bot.%'")
    wipe()
    yield
    wipe()


@pytest.fixture(autouse=True)
def _users(monkeypatch):
    """触发时按建它的账号**现在**的身份跑（triggers.current_owner 现查用户库）：测试账号在库里不存在，
    按 OWNER / OTHER 给一条「在用」的记录。"""
    from app.core import users
    rows = {p["id"]: {**p, "status": "active", "permissions": p.get("permissions") or []} for p in (OWNER, OTHER)}
    monkeypatch.setattr(users, "get_by_id", lambda uid: rows.get(uid))


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run([*GIT, "-C", str(r), "init", "-q", "-b", "main"], check=True)
    (r / "a.txt").write_text("one\n", encoding="utf-8")
    subprocess.run([*GIT, "-C", str(r), "add", "-A"], check=True)
    subprocess.run([*GIT, "-C", str(r), "commit", "-q", "-m", "init"], check=True)
    assert Path(gitwork.repo_root(str(r))).resolve() == r.resolve()
    return r


def _git(r: Path, *a: str) -> str:
    return subprocess.run([*GIT, "-C", str(r), *a], capture_output=True, text=True, check=True).stdout


def test_worktree_commit_merge_cleanup(repo, tmp_path):
    md = tmp_path / "mission"
    g = gitwork.ensure(str(repo), md, "m0000000001", "c0000000001")
    wt = Path(g["path"])
    assert g["branch"] == "bot/m0000000001/c0000000001" and (wt / "a.txt").exists()
    (wt / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    (wt / "b.txt").write_text("new\n", encoding="utf-8")
    res = gitwork.commit(str(wt), g["base"], "改两个文件")
    assert res["changed"] and {f["path"] for f in res["files"]} == {"a.txt", "b.txt"}
    assert "+two" in res["diff"]
    # 再开一次是复用，不会报错
    assert gitwork.ensure(str(repo), md, "m0000000001", "c0000000001")["path"] == g["path"]
    # 工作区脏了不许合
    (repo / "a.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(gitwork.GitError, match="没提交的改动"):
        gitwork.merge(str(repo), g["branch"], "合并")
    _git(repo, "checkout", "--", "a.txt")
    head = gitwork.merge(str(repo), g["branch"], "合并")
    assert (repo / "b.txt").exists() and _git(repo, "rev-parse", "HEAD").strip() == head
    gitwork.cleanup(str(repo), md, "m0000000001")
    assert not wt.exists() and not _git(repo, "branch", "--list", "bot/*").strip()


def test_commit_skips_caches_and_node_modules_symlink(repo, tmp_path):
    """生产真跑时 __pycache__/*.pyc 被自动提交了；软链的 node_modules 也被提交过（替换掉真目录）。"""
    md = tmp_path / "mission"
    g = gitwork.ensure(str(repo), md, "m0000000005", "c0000000005")
    wt = Path(g["path"])
    (wt / "real.py").write_text("x = 1\n", encoding="utf-8")
    for junk in ("__pycache__/real.cpython-312.pyc", "sub/__pycache__/b.pyc", "sub/c.pyc", ".pytest_cache/v/x",
                 "sub/node_modules/pkg/i.js", ".ivyea-task.md"):
        (wt / junk).parent.mkdir(parents=True, exist_ok=True)
        (wt / junk).write_text("junk", encoding="utf-8")
    (wt / "node_modules").symlink_to(tmp_path)
    res = gitwork.commit(str(wt), g["base"], "加一个文件")
    assert [f["path"] for f in res["files"]] == ["real.py"]
    # 只有缓存、没有真改动：不提交空提交，也不报错
    (wt / "__pycache__" / "again.pyc").write_text("junk", encoding="utf-8")
    again = gitwork.commit(str(wt), g["base"], "没改什么")
    assert again["commit"] == res["commit"]


def test_merge_conflict_aborts_cleanly(repo, tmp_path):
    md = tmp_path / "mission"
    g = gitwork.ensure(str(repo), md, "m0000000002", "c0000000002")
    Path(g["path"], "a.txt").write_text("from bot\n", encoding="utf-8")
    gitwork.commit(g["path"], g["base"], "bot 改")
    (repo / "a.txt").write_text("from human\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "human 改")
    with pytest.raises(gitwork.GitError, match="冲突"):
        gitwork.merge(str(repo), g["branch"], "合并")
    assert not _git(repo, "status", "--porcelain").strip()          # 原样退回
    assert (repo / "a.txt").read_text(encoding="utf-8") == "from human\n"


def test_workspace_rules(repo, tmp_path):
    with pytest.raises(gitwork.GitError, match="不是 git 仓库"):
        gitwork.repo_root(str(tmp_path))
    with pytest.raises(gitwork.GitError):
        gitwork.repo_root("/etc")
    from app.core.errors import ServiceError
    with pytest.raises(ServiceError, match="管理员"):
        service._workspace(str(repo), OTHER)
    assert service._workspace(str(repo), OWNER)


def test_numstat_parse():
    rows = gitwork.parse_numstat("3\t1\tsrc/a.py\n-\t-\timg.png\n")
    assert rows == [{"path": "src/a.py", "add": 3, "del": 1, "binary": False},
                    {"path": "img.png", "add": 0, "del": 0, "binary": True}]


# ── 触发器 ───────────────────────────────────────────────────────────────────

def test_schedule_lives_in_unified_scheduler(monkeypatch):
    """定时触发器是统一调度里的一行（ADR-0084）：自动化页上停 / 开它触发器这边看得到；上一次没做完就跳过。"""
    from app.services import schedules
    triggers.register()
    t, token = triggers.create(OWNER, kind="schedule", name="早报", goal="每天整理昨天的销量", cron="0 9 * * *")
    assert token == "" and t["next_at"] > time.time() and t["cron_text"] and t["task_id"]
    row = schedules.get_task(t["task_id"])
    assert row["target"] == f"bot.trigger:{t['id']}" and row["principal"] == OWNER["email"] and row["enabled"]
    assert schedules.target_link(row) == "/bots?tab=auto"
    schedules.update_task(row["id"], enabled=False)                 # 自动化页上停掉
    assert triggers.list_for(OWNER)[0]["enabled"] is False and triggers.list_for(OWNER)[0]["next_at"] is None
    schedules.update_task(row["id"], enabled=True)
    fired: list[str] = []

    async def fake_create(goal, owner, **kw):
        m = new_mission(goal, owner)
        m["status"] = "running"
        store.save(m)
        fired.append(goal)
        return service.view(m)
    monkeypatch.setattr(service, "create", fake_create)
    r = schedules.run_task_now(schedules.get_task(row["id"]), "scheduled")
    assert r["status"] == "done" and "建了工作单" in r["output"] and len(fired) == 1
    r2 = schedules.run_task_now(schedules.get_task(row["id"]), "scheduled")   # 上一次的还在跑
    assert r2["status"] == "skipped" and "没做完" in triggers._load()[0]["last_error"] and len(fired) == 1
    triggers.update(t["id"], OWNER, {"cron": "30 8 * * *"})
    assert schedules.get_task(row["id"])["cron"] == "30 8 * * *"
    triggers.delete(t["id"], OWNER)
    assert schedules.get_task(row["id"]) is None
    with pytest.raises(triggers.TriggerError):
        triggers.create(OWNER, kind="schedule", name="x", goal="每天做点事", cron="99 * * * *")


def test_old_schedule_triggers_migrate_once():
    """老版本自己存 cron 的定时触发器：启动时补登记进统一调度，只补一次。"""
    from app.services import schedules
    from app.services.bots import jobs
    old = {"id": "t_old1", "kind": "schedule", "name": "老早报", "goal": "看昨天销量", "cron": "0 9 * * *",
           "auto_start": True, "workspace": "", "enabled": True, "owner": OWNER, "created_at": 1.0,
           "last_fired": None, "last_mission": "", "fired": 0, "last_error": "", "next_at": 123.0}
    triggers._save([old])
    assert triggers.start() == 1 and triggers.start() == 0
    row = jobs.row(jobs.TRIGGER, "t_old1")
    assert row and row["cron"] == "0 9 * * *" and row["enabled"] and row["next_run"] > time.time()
    assert schedules.get_task(row["id"])["name"] == "Bot 定时：老早报"


def test_webhook_token_only_hash_and_route(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    t, token = triggers.create(OWNER, kind="webhook", name="GitHub", goal="")
    raw = (Path(triggers._path())).read_text(encoding="utf-8")
    assert token and token not in raw and t["token_tail"] == token[-4:]
    got: list[str] = []

    async def fake_fire(trig, extra="", requested_by=None):
        got.append(extra)
        return {"id": "m0000000009", "title": "x"}
    monkeypatch.setattr(triggers, "fire", fake_fire)
    c = TestClient(app)
    assert c.post("/api/bot-hooks/" + "x" * 30, json={"text": "hi"}).status_code == 404
    r = c.post("/api/bot-hooks/" + token, json={"text": "有新 issue：按钮点不动"})
    assert r.status_code == 200 and got == ["有新 issue：按钮点不动"]
    # 别家系统的原样回调：整段当内容
    r = c.post("/api/bot-hooks/" + token, json={"issue": {"title": "崩了"}})
    assert r.status_code == 200 and "崩了" in got[-1]
    # 飞书 relay 转过来的命令
    r = c.post("/api/bot-hooks/" + token, json={"command": "列表"})
    assert r.status_code == 200 and r.json()["ok"] and "running" not in r.json()["text"]
    # 停用后作废；重置后旧令牌作废
    triggers.update(t["id"], OWNER, {"enabled": False})
    assert c.post("/api/bot-hooks/" + token, json={"text": "x"}).status_code == 404
    triggers.update(t["id"], OWNER, {"enabled": True})
    _, token2 = triggers.reset_token(t["id"], OWNER)
    assert c.post("/api/bot-hooks/" + token, json={"text": "x"}).status_code == 404
    assert c.post("/api/bot-hooks/" + token2, json={"command": "帮助"}).json()["text"].startswith("用法")
    # 别人看不到、改不了
    assert triggers.list_for(OTHER) == []
    with pytest.raises(triggers.TriggerError):
        triggers.delete(t["id"], OTHER)


def test_feishu_command_parse():
    assert hooks.parse_command("列表") == {"action": "list"}
    assert hooks.parse_command("") == {"action": "help"}
    assert hooks.parse_command("回 6789-2 批准 好的") == {"action": "reply", "code": "6789-2", "do": "批准", "text": "好的"}
    assert hooks.parse_command("调研露营椅") == {"action": "create", "text": "调研露营椅"}


def test_hook_reply_by_code(monkeypatch):
    m = new_mission("写一段文案", OWNER)
    m["status"] = "needs_you"
    m["cards"] = [{"id": "c0000000001", "title": "写", "status": "needs_you", "needs": {"kind": "rework", "text": "x"},
                   "notes": [], "reviews": [], "summary": "有结果", "outputs": [], "attempts": 3, "deps": []}]
    store.save(m)
    called: list[tuple] = []

    async def fake_reply(mid, cid, text, action, principal, bot=""):
        called.append((mid, cid, action, text))
        return {}
    monkeypatch.setattr(service, "reply", fake_reply)
    code = f"{m['id'][-4:]}-1"
    r = asyncio.run(hooks.handle({"owner": OWNER, "goal": ""}, {"action": "reply", "code": code, "do": "通过", "text": ""}))
    assert r["ok"] and called == [(m["id"], "c0000000001", "pass", "")]
    from app.core.errors import ServiceError
    with pytest.raises(ServiceError):
        asyncio.run(hooks.handle({"owner": OTHER, "goal": ""}, {"action": "reply", "code": code, "do": "通过"}))
    with pytest.raises(ServiceError, match="不认识"):
        asyncio.run(hooks.handle({"owner": OWNER, "goal": ""}, {"action": "reply", "code": code, "do": "随便"}))


# ── 视频档案（纯函数）────────────────────────────────────────────────────────

PROBE = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':
  Duration: 00:01:05.50, start: 0.000000, bitrate: 900 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 1280x720, 800 kb/s, 30 fps, 30 tbr
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, stereo, fltp, 96 kb/s
"""


def test_probe_and_pick_times():
    meta = vd.parse_probe(PROBE)
    assert meta["duration"] == pytest.approx(65.5) and (meta["width"], meta["height"]) == (1280, 720)
    assert meta["has_audio"] and meta["has_video"] and meta["fps"] == 30
    times = vd.pick_times(65.5, [10.0, 10.2, 40.0])
    assert len(times) == vd.MAX_FRAMES and times == sorted(times) and times[0] == 0.5
    assert 10.3 in times and 40.3 in times and 10.5 not in times    # 挨得太近的切换只取一个
    assert vd.pick_times(0, []) == [0.0]
    assert len(vd.pick_times(2.0, [])) <= vd.MAX_FRAMES
    assert vd.parse_scene_times("pts_time:1.5 x pts_time:3.25") == [1.5, 3.25]
    assert vd.clock(65.4) == "01:05" and vd.clock(3725) == "1:02:05"


def test_dossier_says_what_is_missing():
    text = vd.dossier_text("开箱.mp4", {"duration": 65, "width": 1280, "height": 720, "has_audio": True,
                                       "frames": [{"t": 0.5, "i": 0}], "look": "[00:00] 一个盒子",
                                       "asr_note": "系统配置里没有能转写语音的厂商 Key"})
    assert "[00:00] 一个盒子" in text and "没有转写：系统配置里没有" in text and "01:05" in text


def test_transcriber_picks_first_configured(monkeypatch):
    from app.services.quota import keys
    monkeypatch.setattr(keys, "api_keys", lambda v: ["k"] if v == "openai" else [])
    assert vd.transcriber()[:2] == ("openai", "whisper-1")
    monkeypatch.setattr(keys, "api_keys", lambda v: [])
    assert vd.transcriber() is None
    with pytest.raises(vd.VideoError, match="没有能转写"):
        asyncio.run(vd.transcribe(Path("x.mp3")))


def test_transcribe_falls_through_bad_key(monkeypatch, tmp_path):
    """生产实测：排第一的硅基流动 Key 失效（401），以前直接「没有转写」，后面配好的几家没试。"""
    from app.services.quota import keys
    monkeypatch.setattr(keys, "api_keys", lambda v: ["k"] if v in ("siliconflow", "groq") else [])
    tried: list[str] = []

    async def fake(audio, vendor, model, label, key):
        tried.append(vendor)
        if vendor == "siliconflow":
            raise vd.VideoError("硅基流动 转写失败（HTTP 401）")
        return "你好", f"{label} {model}"
    monkeypatch.setattr(vd, "_transcribe_with", fake)
    text, by = asyncio.run(vd.transcribe(tmp_path / "a.mp3"))
    assert text == "你好" and tried == ["siliconflow", "groq"] and "Groq" in by

    async def all_bad(audio, vendor, model, label, key):
        raise vd.VideoError(f"{vendor} 坏了")
    monkeypatch.setattr(vd, "_transcribe_with", all_bad)
    with pytest.raises(vd.VideoError, match="siliconflow 坏了；groq 坏了"):
        asyncio.run(vd.transcribe(tmp_path / "a.mp3"))


def test_short_video_clock_has_tenths_and_batches_follow_backend_cap():
    """几秒的片子按整秒写会有两个「00:02」；一批几帧跟后端一次最多收几张图走（写死 6 时实测只到了 4 张）。"""
    from app.services.agent_backends.media import MAX_IMAGES
    assert vd.clock(2.0, fine=True) == "00:02.0" and vd.clock(2.5, fine=True) == "00:02.5"
    assert vd.clock(65.44, fine=True) == "01:05.4"
    text = vd.dossier_text("短.mp4", {"duration": 6, "frames": [{"t": 2.0, "i": 0}, {"t": 2.6, "i": 1}], "look": "x"})
    assert "00:02.0、00:02.6" in text
    assert vd.FRAMES_PER_LOOK == MAX_IMAGES


@pytest.mark.skipif(not vd.ffmpeg_exe(), reason="这台机器没有 ffmpeg")
def test_real_ffmpeg_end_to_end(tmp_path, monkeypatch):
    """有 ffmpeg 时用它现生成一段 3 秒带声音的测试片，走一遍抽帧 / 抽音轨（看图和转写换成假的）。"""
    monkeypatch.setattr(vd, "root", lambda: tmp_path)
    job = vd.new_job("测试.mp4", "alice@x")
    src = vd.job_dir(job.id) / "source.mp4"
    subprocess.run([vd.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "3", "-shortest", "-pix_fmt", "yuv420p", "-y", str(src)],
                   check=True, timeout=60)

    async def look(vid, frames, duration=0.0):
        return "\n".join(f"[{vd.clock(f['t'])}] 彩条" for f in frames)

    async def transcribe(audio):
        assert audio.exists() and audio.stat().st_size > 1000
        return "（测试音）", "假转写"
    monkeypatch.setattr(vd, "look", look)
    monkeypatch.setattr(vd, "transcribe", transcribe)
    done = asyncio.run(vd.run(job))
    assert done.status == "done", done.error
    assert 1 <= len(done.meta["frames"]) <= vd.MAX_FRAMES and vd.frame_path(job.id, 0).exists()
    assert "彩条" in done.meta["dossier"] and "（测试音）" in done.meta["dossier"]


# ── 跑着时的能力：声明了 inject / permissions 但没有 chat() 的那家不能算支持（ADR-0081）──────────────

def test_live_caps_need_chat_not_just_declared_caps():
    from app.services.agent_backends import registry
    from app.services.bots import runner

    for bid in registry.ids():
        backend = registry.get(bid)
        caps = backend.capabilities()
        live = runner.live_caps(bid)
        if not hasattr(backend, "chat"):
            assert live == {"inject": False, "permissions": False}, f"{bid} 没有 chat() 却被当成能跑着接话"
        else:
            assert live == {"inject": bool(caps.inject), "permissions": bool(caps.permissions)}
    # 每一家都在（卡片编辑里要提前说清楚没分派到的那家支不支持）
    from app.services.bots import personas
    assert set(runner.all_live_caps()) == set(registry.ids()) | {p["id"] for p in personas.available()}
