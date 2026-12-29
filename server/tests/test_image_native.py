"""内置出图只认当前账号与当前任务的图片，测试用临时工作区。"""
import asyncio
import base64
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from app.core.errors import ServiceError
from app.services import assistant_media as media, image_model as im, image_translate as tr
from app.services.agent_backends import codex_images as codex
from app.services.agent_backends.protocol import AgentError
from app.services.bots import runner
from app.services.listing import images


@pytest.fixture
def native(monkeypatch, tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (180, 180), "white").save(buf, "PNG")
    cfg = {"image_source": "agent", "image_api_key": "unused", "image_base_url": "https://invalid.example"}
    class Native:
        label = "测试"
        calls = []
        problem = ""
        raw = buf.getvalue()

        def capabilities(self):
            return SimpleNamespace(image_generation=True)

        def image_problem(self):
            return self.problem

        async def generate_image(self, prompt, size, images):
            self.calls.append((size, images))
            return self.raw
    agent = Native()
    monkeypatch.setattr(im._hs, "load", lambda: cfg)
    monkeypatch.setattr(im, "require", lambda: pytest.fail("内置生图不应使用图片 API"))
    monkeypatch.setattr(im.registry, "current", lambda: agent)
    monkeypatch.setattr(im.registry, "current_id", lambda: "native")
    monkeypatch.setattr(im.registry, "get", lambda _: agent)
    monkeypatch.setattr(im, "settings", SimpleNamespace(data_dir=tmp_path))
    for name in ("_JOBS_DIR", "_SHOTS_DIR", "_REFS_DIR"):
        monkeypatch.setattr(media, name, tmp_path / name)
    monkeypatch.setattr(media, "_EDIT_JOBS", {})
    monkeypatch.setattr(tr, "DB_PATH", tmp_path / "db.sqlite")
    monkeypatch.setattr(tr, "WORKSPACE_DIR", tmp_path)
    return agent, cfg


@pytest.mark.asyncio
async def test_native_job_roundtrip_and_work_order(native, tmp_path, monkeypatch):
    agent, cfg = native
    assert im.status()["image_ready"]
    source, _ = media.store_session_image(agent.raw)
    from app.services import ivyea_ops_tools
    monkeypatch.setattr(ivyea_ops_tools, "_audit", lambda *a: None)
    owner = {"id": "admin", "role": "admin", "email": "operator@example.invalid"}
    assert "image_generate" in {t["name"] for t in runner.program_tools(owner)}
    job = await runner.run_program(owner, "image_generate", {"prompt": "白底", "image_urls": [source]}, jti="test")
    assert job["ok"], job
    task = job["result"]["task_id"]
    for _ in range(80):
        if (await media.image_status(task))["status"] != "processing":
            break
        await asyncio.sleep(.02)
    assert agent.calls == [("1024x1024", [agent.raw])]
    media._EDIT_JOBS.clear()
    cfg["image_source"] = "api"
    data = await media.image_status(task)
    assert data["status"] == "completed" and await media.source_image(data["images"][0]) == agent.raw
    saved = await runner.collect_images(task, tmp_path)
    assert (tmp_path / saved["images"][0]).read_bytes() == agent.raw
    assert (await media.image_status("draw_../../etc/passwd"))["status"] == "failed"


@pytest.mark.asyncio
async def test_listing_canvas_and_translation_share_native(native, tmp_path):
    agent, _ = native
    uri = "data:image/png;base64," + base64.b64encode(agent.raw).decode()
    result = await images.generate_image_core("p", "白底图", "hero", "1600x1600", [uri])
    with Image.open(tmp_path / result["url"].split("/")[-1]) as saved:
        assert saved.size == (1600, 1600)
    translated = await tr._translate_one(uri, "1024x1024", "DE", "p")
    assert (tmp_path / translated["url"].split("/")[-1]).read_bytes() == agent.raw
    assert agent.calls == [("1024x1024", [agent.raw])] * 2


@pytest.mark.asyncio
async def test_no_reroute_on_switch_login_or_limit(native, monkeypatch):
    agent, cfg = native
    assert im._hs.image_source({}) == "agent"
    assert im._hs.image_source({**cfg, "image_source": ""}) == "api"
    agent.problem = "未登录"
    assert not im.ready() and im.status()["api_ready"]
    with pytest.raises(ServiceError, match="未登录"):
        await media.submit_image("构图")
    agent.problem = ""

    @im.fixed_source
    async def batch():
        assert im.generator() is agent
        cfg["image_source"] = "api"
        im.generator()

    with pytest.raises(ServiceError, match="已变更"):
        await batch()
    assert im.generator() is None
    with pytest.raises(ServiceError, match="已变更"):
        await media.submit_image("商品", expected_source="agent")
    with pytest.raises(ServiceError, match="已变更"):
        await images.run_render_set("p", images.RenderSetReq(expected_source="agent"))
    with pytest.raises(ServiceError, match="已变更"):
        await images.run_render_image("p", images.RenderImageReq(index=0, expected_source="agent"))
    with pytest.raises(ServiceError, match="已变更"):
        await tr.translate_image(tr.TranslateReq(image_id="x", target_langs=["US"], expected_source="agent"))
    cfg["image_source"] = "agent"
    async def limited(*args):
        raise AgentError("native", "额度不足", kind="limit")
    monkeypatch.setattr(agent, "generate_image", limited)
    with pytest.raises(ServiceError) as caught:
        await im.draw(agent, "图", "1024x1024", [])
    assert caught.value.status_code == 429
    with pytest.raises(ServiceError, match="图片无效"):
        await im.draw(agent, "图", "1024x1024", [b"fake"])


class Conversation:
    def __init__(self, account="chatgpt", extra=None):
        self.sent = []
        self.account = account
        self.extra = extra or {}
        self.stderr = ""

    async def send(self, packet):
        self.sent.append(json.loads(packet))

    async def lines(self):
        for i, result in enumerate([{}, {"account": {"type": self.account}},
                                    {"modelProvider": "openai", "thread": {"id": "thread1"}},
                                    {"turn": {"id": "turn1"}}], 1):
            yield json.dumps({"id": i, "result": result})
        for tid in ("another", "thread1"):
            yield json.dumps({"method": "item/completed", "params": {
                "threadId": tid, "turnId": "turn1", "item": self.extra if tid == "thread1" else {
                    "type": "imageGeneration", "result": "eA=="}}})
        yield json.dumps({"method": "turn/completed", "params": {"threadId": "thread1", "turn": {}}})


@pytest.mark.asyncio
async def test_only_chatgpt_and_matching_image_tool_accepted():
    run = Conversation("apiKey")
    with pytest.raises(AgentError, match="ChatGPT"):
        await codex._conversation(run, "/tmp", [], "")
    assert [p["method"] for p in run.sent] == ["initialized", "account/read"]
    with pytest.raises(AgentError, match="未返回"):
        await codex._conversation(Conversation(extra={"type": "agentMessage", "text": "已生成"}), "/tmp", [], "")
    valid = Conversation(extra={"type": "imageGeneration", "result": "YWJj"})
    assert await codex._conversation(valid, "/tmp", [], "") == b"abc"
    assert valid.sent[2]["params"]["sandbox"] == "read-only"
    with pytest.raises(AgentError) as caught:
        codex._result({"status": "failed", "failure": "usageLimitExceeded"}, "thread1")
    assert caught.value.kind == "limit"
