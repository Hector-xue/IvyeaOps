"""任务台上传两条路（services/agent_console）：会话附件只抽正文不入库，知识库上传带大小上限。

2026-12-08 解耦整改把这两段从 routers/ivyea_agent.py 挪到服务层；以前没有测试覆盖。
"""
from __future__ import annotations

import pytest

from app.core.errors import ServiceError
from app.services import agent_console as ac


def test_session_file_limits():
    with pytest.raises(ServiceError) as e:
        ac.extract_session_file("big.pdf", b"x" * (ac._SESSION_FILE_MAX_BYTES + 1))
    assert e.value.status_code == 413
    with pytest.raises(ServiceError) as e:
        ac.extract_session_file("empty.txt", b"")
    assert e.value.status_code == 400


def test_old_agent_without_extract_says_upgrade_instead_of_ingesting(monkeypatch):
    def old_agent(fn, payload):
        raise ServiceError(502, "IvyeaAgent HTTP 404: not_found /v1/files/extract")
    monkeypatch.setattr(ac, "_call", old_agent)
    with pytest.raises(ServiceError) as e:
        ac.extract_session_file("a.pdf", b"%PDF")
    assert e.value.status_code == 501 and "升级" in e.value.detail


def test_unreadable_file_names_the_most_specific_reason(monkeypatch):
    monkeypatch.setattr(ac, "_call", lambda fn, payload: {
        "text": "", "warnings": ["unknown_binary_or_empty_text", "looks_binary"]})
    with pytest.raises(ServiceError) as e:
        ac.extract_session_file("a.bin", b"\x00\x01")
    assert e.value.status_code == 422 and "二进制" in e.value.detail and "a.bin" in e.value.detail


def test_extracted_text_is_returned_and_original_kept(monkeypatch):
    from app.services import assistant_media
    sent = {}

    def fake_call(fn, payload):
        sent.update(payload)
        return {"text": " 报价单正文 ", "chars": 5}
    monkeypatch.setattr(ac, "_call", fake_call)
    monkeypatch.setattr(assistant_media, "store_session_file", lambda data, name: f"/files/{name}")
    out = ac.extract_session_file("报价.pdf", b"%PDF-1")
    assert sent["filename"] == "报价.pdf" and sent["content_base64"] == "JVBERi0x"
    assert out == {"ok": True, "name": "报价.pdf", "text": "报价单正文", "url": "/files/报价.pdf",
                   "chars": 5, "truncated": False, "warnings": []}


def test_knowledge_upload_payload_and_limit(monkeypatch):
    sent = {}
    monkeypatch.setattr(ac, "_call", lambda fn, payload: (sent.update(payload), {"ok": True})[1])
    assert ac.knowledge_upload("a.md", b"a", card_id="user.x", tags="a, b,,", source_type="", license="")["ok"]
    assert sent["id"] == "user.x" and sent["tags"] == ["a", "b"]
    assert sent["source_type"] == "user" and sent["license"] == "user_supplied"
    with pytest.raises(ServiceError) as e:
        ac.knowledge_upload("big.md", b"x" * (25 * 1024 * 1024 + 1))
    assert e.value.status_code == 413
