"""任务台作图与会话媒体：文生图 / 改图任务、附图短句柄、Agent 回答里的图、会话附件原件。

原来写在 routers/assistant.py 里，于是 Agent 工具（ivyea_ops_tools）、能力调用
（capabilities.invoke）、知识库上传（routers/ivyea_agent）都得 import 路由才能存一张图
（2026-12-08 解耦整改，见 docs/decisions/0062）。生图账号只有一套，见 services/image_model.py。
"""
from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
import hashlib
import itertools
from functools import lru_cache
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import List
from urllib.parse import quote

import httpx

from app.core.errors import ServiceError
from app.core.skill_paths import STUDIO_ROOT
from app.services import image_model as _im
from app.services.agent_context import current_principal

logger = logging.getLogger("ivyea.services.assistant_media")


# ── Image-to-image editing via /images/edits ────────────────────────────────
# /images/edits truly EDITS the given image (preserves its content), unlike
# /images/generations + image_urls which only generates a *new* image inspired by
# the reference. The edits endpoint is synchronous (~70-90s), so we run it as a
# small in-memory background job and expose the same task_id/poll interface the
# text-to-image path already uses.
_EDIT_JOBS: dict[str, dict] = {}

# Edit jobs are also written to disk so a completed image survives a backend
# restart (the poll can still fetch it) and an interrupted job reports a clear
# message instead of "任务不存在". ~/.hermes/imagegen-jobs/ (respects HERMES_HOME).
_JOBS_DIR: Path = STUDIO_ROOT.parent / "imagegen-jobs"


_UNCONFIRMED = "作图结果尚未确认，请核对服务商回执或历史记录，不要重复提交"


def _owner() -> str:
    principal = current_principal()
    if not principal.get("id"):
        raise ServiceError(403, "无法核实作图账号")
    return str(principal["id"])


def _require_owner(record: dict | None) -> None:
    # 历史文件没有可验证的归属，不能按首次查询者认领。
    if not isinstance(record, dict) or record.get("owner") != _owner():
        raise ServiceError(404, "当前账号没有可读取的作图回执，请核对历史记录")


def _provider(config: dict) -> str:
    return hashlib.sha256((config["base_url"] + "\0" + config["api_key"]).encode()).hexdigest()


def _receipt(task_id: str) -> Path:
    # 对外保留服务商原任务号，内部不允许用外部 ID 构造文件路径。
    return _job_file("remote_" + hashlib.sha256(task_id.encode()).hexdigest())


def _bind_remote(task_id: str, config: dict, count: int, *, size="", prompt="") -> None:
    if task_id in (".", "..") or not task_id.strip() or task_id.startswith(("draw_", "edit_", "sync_")):
        raise ServiceError(502, _UNCONFIRMED)
    proof = {"owner": _owner(), "provider": _provider(config), "count": count}
    path = _receipt(task_id)
    try:
        _JOBS_DIR.mkdir(parents=True, exist_ok=True)
        # 重复编号不能把之前的任务转给后提交的账号。
        with path.open("x", encoding="utf-8") as output:
            json.dump(dict(proof, id=task_id, size=size, prompt=prompt[:240],
                           ts=time.time(), status="submitted"), output)
        _prune_job_files()
    except FileExistsError:
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(old, dict) and all(old.get(k) == v for k, v in proof.items()):
                return
            # 两次回执指向不同主体时不再允许任一方查询。
            path.write_text("{}", encoding="utf-8")
        except (OSError, ValueError):
            pass
        raise ServiceError(502, _UNCONFIRMED) from None
    except OSError:
        raise ServiceError(502, _UNCONFIRMED) from None


def _remote_proof(task_id: str) -> dict:
    try:
        record = json.loads(_receipt(task_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = None
    _require_owner(record)
    return record


def _prune_edit_jobs() -> None:
    if len(_EDIT_JOBS) <= 60:
        return
    for k in sorted(_EDIT_JOBS, key=lambda j: _EDIT_JOBS[j].get("ts", 0.0))[: len(_EDIT_JOBS) - 60]:
        if _EDIT_JOBS[k].get("status") != "running":
            _EDIT_JOBS.pop(k, None)


def _job_file(job_id: str) -> Path:
    # job_id is our own uuid-hex ("edit_<hex>") — no path traversal risk.
    return _JOBS_DIR / f"{job_id}.json"


def _persist_job(job_id: str) -> None:
    """Write-through the in-memory job record to disk (best-effort)."""
    j = _EDIT_JOBS.get(job_id)
    if j is None:
        return
    try:
        _JOBS_DIR.mkdir(parents=True, exist_ok=True)
        _job_file(job_id).write_text(
            json.dumps({**j, "id": job_id}, ensure_ascii=False), encoding="utf-8"
        )
        _prune_job_files()
    except Exception:
        logger.debug("_JOBS_DIR.mkdir 失败（旁路，已忽略）", exc_info=True)


def _load_job(job_id: str) -> dict | None:
    if not re.fullmatch(r"(edit|sync|draw)_[0-9a-f]{16}", job_id):
        return None
    try:
        return json.loads(_job_file(job_id).read_text(encoding="utf-8"))
    except Exception:
        return None


def _prune_job_files() -> None:
    try:
        files = sorted(_JOBS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for p in files[:-120]:  # keep the 120 most recent on disk
            p.unlink(missing_ok=True)
    except Exception:
        logger.debug("sorted 失败（旁路，已忽略）", exc_info=True)


def _sweep_orphaned_jobs() -> None:
    """On startup, in-memory jobs are empty, so any persisted "running" job is
    orphaned by a previous process (the background asyncio task cannot resume
    across a restart). The upstream may still have accepted the request."""
    try:
        for p in _JOBS_DIR.glob("*.json"):
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if j.get("status") == "running":
                j["status"] = "unknown"
                j["error"] = "服务重启中断本机等待，" + _UNCONFIRMED
                p.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
    except Exception:
        logger.debug("try 失败（旁路，已忽略）", exc_info=True)


_sweep_orphaned_jobs()


# ── 附图引用句柄（任务台的图生图靠它）────────────────────────────────────────
#
# 任务台里用户贴一张图说"把它改成夜景"，agent 要把这张图当原图传给 image_generate。
# 但 data URL 有几百 KB —— 让它穿过模型的工具调用参数是不可能的（光 base64 就能
# 撑爆上下文，而且模型会逐字重抄，抄错一位图就废了）。
#
# 所以图**不进模型**：ops 这边先把它落盘换一个短句柄 `ivyea-ref://<id>`，只把句柄
# 告诉 agent；agent 原样把句柄传回 image_generate，服务端再从盘上取回原图。
# 模型全程没碰过图片本体。
_REFS_DIR: Path = STUDIO_ROOT.parent / "imagegen-refs"
_REF_SCHEME = "ivyea-ref://"
_MAX_REF_BYTES = 12 * 1024 * 1024
_KEEP_REFS = 200


def _ref_file(ref_id: str) -> Path | None:
    """句柄 → 盘上的文件。**只认自己发的 uuid-hex**，杜绝路径穿越。"""
    ref_id = (ref_id or "").strip()
    if not ref_id or len(ref_id) > 40 or not all(c in "0123456789abcdef" for c in ref_id):
        return None
    hit = sorted(_REFS_DIR.glob(f"{ref_id}.*"))
    return hit[0] if hit else None


#: 进程内自增序号。见 _new_ref_id —— 毫秒级时间戳不足以给同一批图定先后。
_REF_SEQ = itertools.count()


def _new_ref_id() -> str:
    """毫秒时间戳（定宽 hex）+ 进程内自增序号 + 随机尾巴。

    **前缀是为了让文件名按时间排序**：清理旧图时不能拿 mtime 排 —— 同一毫秒内落
    的几张图 mtime 会并列，谁被删就看文件系统心情，用户刚贴的那张也可能被清掉，
    然后 agent 一调 image_generate 就是"附图引用已过期"。

    **但毫秒本身也不够细。** 一次贴 6 张图在快机器上会全落进同一毫秒，那时前缀
    完全相同，排序退回到那条随机尾巴 —— 刚贴的那张照样可能排在最前面被当成"最旧的"
    删掉，正是上面这段注释想避免的事，只是从 mtime 挪到了文件名。CI 上偶发复现
    （同一个 PR 里 ubuntu 两个 py 版本齐挂、macOS/Windows 全过，就是这个时序差）。
    加一个进程内自增序号，同一毫秒内也有严格先后。
    """
    return f"{int(time.time() * 1000):011x}{next(_REF_SEQ) & 0xFFFF:04x}{uuid.uuid4().hex[:5]}"


def _prune_refs() -> None:
    try:
        files = sorted(_REFS_DIR.glob("*.*"), key=lambda p: p.name)
        for p in files[:-_KEEP_REFS]:
            p.unlink(missing_ok=True)
    except Exception:
        logger.debug("_prune_refs 失败（旁路，已忽略）", exc_info=True)


async def _source_to_bytes(url: str) -> tuple[bytes, str]:
    """Return (image_bytes, mime) from an ivyea-ref:// handle, a base64 data URL,
    or an http(s) URL."""
    if url.startswith("/api/assistant/session-image/"):
        file, mime = session_image(url.rsplit("/", 1)[-1])
        return file.read_bytes(), mime
    if url.startswith(_REF_SCHEME):
        path = _ref_file(url[len(_REF_SCHEME):])
        if path is None or not path.exists():
            raise ValueError("附图引用已过期或不存在，请重新上传原图")
        ext = path.suffix.lstrip(".").lower()
        mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext or 'png'}"
        return path.read_bytes(), mime
    if url.startswith("data:"):
        head, _, b64 = url.partition(",")
        mime = head[5:].split(";")[0] or "image/png"
        return base64.b64decode(b64), mime
    from app.services import web_snapshot
    remote = httpx.URL(url)
    if remote.scheme not in ("http", "https") or not remote.host or remote.userinfo:
        raise ValueError("请上传原图或提供公开图片链接")
    # 固定到已检查的公网 IP，保持原 Host 和 TLS 域名校验。
    addresses = await asyncio.to_thread(web_snapshot._require_public, remote.host)
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=20), trust_env=False) as c:
        async with c.stream("GET", remote.copy_with(host=addresses[0]), headers={"Host": remote.netloc.decode()},
                            extensions={"sni_hostname": remote.host}) as r:
            r.raise_for_status()
            raw = bytearray()
            async for chunk in r.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > _MAX_SHOT_BYTES:
                    raise ValueError("参考图超过 12 MB")
            return bytes(raw), (r.headers.get("content-type") or "image/png").split(";")[0]


async def source_image(url: str) -> bytes:
    try:
        return (await _source_to_bytes(url))[0]
    except ServiceError:
        raise
    except Exception as exc:
        raise ServiceError(422, "读取参考图失败，请检查图片链接或重新上传") from exc


def _declined(code: int) -> str:
    if code in (401, 403):
        return "作图授权失效，请检查模型配置与账号权限"
    if code == 429:
        return "作图请求达到服务商限额，请稍后核对额度"
    return f"服务商拒绝了作图请求（HTTP {code}），请检查参数"


def _submission_data(response) -> list[dict]:
    if 400 <= response.status_code < 500 and response.status_code != 408:
        # 401 是上游认证拒绝，不能让工作台前端误判用户自己的登录已失效。
        code = 403 if response.status_code == 401 else response.status_code
        raise ServiceError(code, _declined(code))
    if not 200 <= response.status_code < 300:
        raise ServiceError(502, _UNCONFIRMED)
    try:
        payload = response.json()
    except ValueError:
        raise ServiceError(502, _UNCONFIRMED) from None
    if not isinstance(payload, dict) or payload.get("error") or payload.get("ok") is False:
        raise ServiceError(502, _UNCONFIRMED)
    data = payload.get("data")
    if not isinstance(data, list) or not data or not all(isinstance(item, dict) for item in data):
        raise ServiceError(502, _UNCONFIRMED)
    return data


def _image_link(value) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if re.fullmatch(r"/api/assistant/session-image/[\w.-]+", value):
        return True
    if re.match(r"^data:image/(png|jpeg|webp);base64,", value):
        try:
            return bool(base64.b64decode(value.split(",", 1)[1], validate=True))
        except ValueError:
            return False
    try:
        url = httpx.URL(value)
        return url.scheme in ("https", "http") and bool(url.host) and not url.userinfo and "%" not in url.host
    except (httpx.InvalidURL, ValueError):
        return False


def _images(data: list[dict]) -> list[str]:
    images = []
    for item in data:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        b64 = item.get("b64_json")
        if isinstance(b64, str) and b64.strip():
            url = "data:image/png;base64," + b64
        images.extend(x for x in (url if isinstance(url, list) else [url]) if _image_link(x))
    return images


async def _run_edit_job(job_id: str, model: str, prompt: str, size: str, key: str, base: str, image_url: str) -> None:
    job = _EDIT_JOBS[job_id]
    submitted = False
    try:
        img, mime = await _source_to_bytes(image_url)
        ext = "jpg" if ("jpe" in mime or "jpg" in mime) else ("webp" if "webp" in mime else "png")
        files = {"image": (f"source.{ext}", img, mime or "image/png")}
        data = {"model": model, "prompt": prompt, "size": size, "n": "1"}
        # 服务商没有可核验的幂等约定。请求发送后即使网关超时也不能自动重发。
        async with httpx.AsyncClient(timeout=httpx.Timeout(280, connect=30)) as c:
            submitted = True
            response = await c.post(f"{base}/images/edits", data=data, files=files,
                                    headers={"Authorization": f"Bearer {key}"})
        images = _images(_submission_data(response))
        if not images:
            raise ServiceError(502, _UNCONFIRMED)
        job.update(status="completed", images=images, error=None)
    except asyncio.CancelledError:
        job.update(status="unknown" if submitted else "cancelled", error=_UNCONFIRMED if submitted else "已取消")
        raise
    except ServiceError as exc:
        if submitted and exc.status_code >= 500:
            job.update(status="unknown", error=_UNCONFIRMED)
        else:
            job.update(status="failed", error=exc.detail if submitted else "读取参考图失败，请重新检查图片")
    except Exception:
        job.update(status="unknown" if submitted else "failed",
                   error=_UNCONFIRMED if submitted else "读取参考图失败，请重新检查图片")
    finally:
        _persist_job(job_id)


async def _draw_job(job_id, agent, prompt, size, refs, count):
    job = _EDIT_JOBS[job_id]
    try:
        inputs = [await source_image(url) for url in refs]
        for _ in range(count):
            raw = await _im.draw(agent, prompt, size, inputs)
            url, _ = await asyncio.to_thread(store_session_image, raw)
            job["images"].append(url)
            _persist_job(job_id)
        job.update(status="completed")
    except ServiceError as exc:
        if exc.status_code >= 500:
            job.update(status="unknown", error=_UNCONFIRMED)
        else:
            job.update(status="partial" if job["images"] else "failed", error=_declined(exc.status_code))
    except asyncio.CancelledError:
        job.update(status="unknown", error=_UNCONFIRMED)
        raise
    except Exception as exc:
        logger.warning("内置生图未完成 %s", type(exc).__name__)
        job.update(status="unknown", error=_UNCONFIRMED)
    finally:
        _persist_job(job_id)


async def submit_image(prompt: str, size: str = "1024x1024", n: int = 1,
                       image_urls: List[str] | None = None, *, expected_source: str = "") -> dict:
    """Submit an image job (async). Returns a task_id the client polls via
    /image/status. With a source image -> true editing (/images/edits, run as a
    background job); otherwise text-to-image (/images/generations)."""
    if not prompt.strip():
        raise ServiceError(400, "提示词不能为空")

    owner = _owner()
    refs = [u for u in (image_urls or []) if isinstance(u, str) and u.strip()]
    agent = await asyncio.to_thread(_im.generator)
    if expected_source and expected_source != ("agent" if agent else "api"):
        raise ServiceError(409, "作图来源已变更，请刷新后重新确认")
    if agent:
        if len(refs) > 4:
            raise ServiceError(422, "一次最多传 4 张参考图")
        job_id = "draw_" + uuid.uuid4().hex[:16]
        _EDIT_JOBS[job_id] = {"owner": owner, "prompt": prompt[:240], "size": size, "status": "running", "images": [], "error": None, "ts": time.time()}
        _prune_edit_jobs()
        _persist_job(job_id)
        asyncio.create_task(_draw_job(job_id, agent, prompt, size, refs, min(4, max(n, 1))))
        return {"task_id": job_id}
    ic = _im.require()
    key = ic["api_key"]
    if refs:
        # Image-to-image: edit the (first) source image so its content is kept.
        job_id = "edit_" + uuid.uuid4().hex[:16]
        _EDIT_JOBS[job_id] = {"owner": owner, "prompt": prompt[:240], "size": size, "status": "running", "images": [], "error": None, "ts": time.time()}
        _prune_edit_jobs()
        _persist_job(job_id)  # if the backend restarts mid-edit, the startup sweep flags it
        asyncio.create_task(_run_edit_job(job_id, ic["model"], prompt, size, key, ic["base_url"], refs[0]))
        return {"task_id": job_id}

    # 文生图。有的平台异步给 task_id（再查 /tasks/{id}），标准 OpenAI 兼容的同步给
    # data[*].b64_json/url，两种都收。
    payload = {"model": ic["model"], "prompt": prompt, "n": min(max(n, 1), 4), "size": size}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=30)) as c:
            r = await c.post(f"{ic['base_url']}/images/generations", json=payload,
                             headers={"Authorization": f"Bearer {key}"})
    except Exception:
        raise ServiceError(502, _UNCONFIRMED) from None
    data = _submission_data(r)
    tid = data[0].get("task_id")
    if tid:
        if not isinstance(tid, (str, int)) or isinstance(tid, bool):
            raise ServiceError(502, _UNCONFIRMED)
        _bind_remote(str(tid), ic, payload["n"], size=size, prompt=prompt)
        return {"task_id": str(tid)}

    images = _images(data)
    if not images:
        raise ServiceError(502, _UNCONFIRMED)
    partial = len(images) < payload["n"]
    job_id = "sync_" + uuid.uuid4().hex[:16]
    _EDIT_JOBS[job_id] = {"owner": owner, "prompt": prompt[:240], "size": size, "status": "partial" if partial else "completed", "images": images,
                          "error": "只收到部分图片，请核对回执" if partial else None, "ts": time.time()}
    _prune_edit_jobs()
    _persist_job(job_id)
    return {"task_id": job_id}


def store_ref(data_url: str) -> dict:
    """把一张 data URL 附图落盘，返回 `ivyea-ref://<id>` 句柄。

    返回的句柄可以原样传给 image_generate 的 image_urls 做图生图 —— 图片本体
    留在服务器上，模型只经手这一小串字符。
    """
    url = (data_url or "").strip()
    if not url.startswith("data:image/"):
        raise ServiceError(400, "data_url 必须是 data:image/... 开头的 data URI")
    head, _, b64 = url.partition(",")
    if not b64:
        raise ServiceError(400, "data_url 里没有 base64 内容")
    try:
        raw = base64.b64decode(b64)
    except Exception:
        raise ServiceError(400, "data_url 的 base64 解不开")
    if not raw:
        raise ServiceError(400, "图片是空的")
    if len(raw) > _MAX_REF_BYTES:
        raise ServiceError(413, "图片过大（>12MB），请压缩后再试")
    mime = head[5:].split(";")[0] or "image/png"
    sub = mime.split("/")[-1].lower()
    ext = {"jpeg": "jpg", "svg+xml": "svg"}.get(sub, sub if sub.isalnum() else "png")
    ref_id = _new_ref_id()
    try:
        _REFS_DIR.mkdir(parents=True, exist_ok=True)
        (_REFS_DIR / f"{ref_id}.{ext}").write_bytes(raw)
    except Exception as e:  # noqa: BLE001
        raise ServiceError(500, f"附图落盘失败：{e}")
    _prune_refs()
    return {"ref": f"{_REF_SCHEME}{ref_id}", "bytes": len(raw)}


def ref_image(ref_id: str) -> tuple[Path, str]:
    """按句柄取回原图 —— 会话记录里那张缩略图就是从这里来的。

    历史会话是从 agent 的存档里恢复的，而存档里只有文字（图片本体从来不进模型）。
    没有这个出口的话，刷新之后"我发过一张图"这件事在界面上就彻底消失了 —— 用户的
    原话是"会话记录里面也没有展示我发送的图片"。

    句柄只认自己发的 uuid-hex（`_ref_file` 里堵的路径穿越），落盘的图只保留最近
    _KEEP_REFS 张，过期的返回 404，由前端显示成"附图已过期"。
    """
    path = _ref_file(ref_id)
    if path is None or not path.exists():
        raise ServiceError(404, "附图引用已过期或不存在")
    ext = path.suffix.lstrip(".").lower()
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext or 'png'}"
    return path, mime


# ── Agent 回答里夹的图（show_image 工具）─────────────────────────────────────
#
# 和上面那个 imagegen-refs **故意分开存**。那个库是"用户刚贴的原图"的中转站，
# 只留最近 _KEEP_REFS(200) 张、转得飞快 —— 而这里存的是**已经写进会话存档的图**：
# 模型把 `![](…)` 写进了回答正文，那段文字会一直躺在会话记录里。混进那个库的话，
# 200 张一冲，几天前的会话打开就是一排碎图，而正文还言之凿凿地在描述它们。
_SHOTS_DIR: Path = STUDIO_ROOT.parent / "session-images"
_MAX_SHOT_BYTES = 12 * 1024 * 1024
_KEEP_SHOTS = 4000

#: 认得出的图片魔数。**按文件头判，不按扩展名** —— show_image 收的是模型给的
#: 路径，扩展名是它说了算的，只看后缀等于让模型决定"这个文件算不算图片"，
#: 那这个出口就成了任意文件外泄通道。
_IMAGE_MAGIC: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
    (b"BM", "bmp", "image/bmp"),
)
# SVG **故意不收**：它是文本，能带 <script>，而这个出口是同源的 —— 收下它等于
# 让模型往用户的会话里塞一段同源可执行脚本。要展示矢量图就先转成 png。


def _sniff_image(raw: bytes) -> tuple[str, str] | None:
    """(扩展名, mime)，认不出来就是 None。webp/avif 是 RIFF/ftyp 容器，单独判。"""
    for magic, ext, mime in _IMAGE_MAGIC:
        if raw.startswith(magic):
            return ext, mime
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp", "image/webp"
    if raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis"):
        return "avif", "image/avif"
    return None


def _shot_file(name: str) -> Path | None:
    """`<hex-id>.<ext>` → 盘上的文件。**只认自己发的名字**，杜绝路径穿越。

    URL 里带扩展名是有意的：前端判"这条链接是不是图"要靠后缀（reportFormat 的
    looksLikeImage），不带后缀的裸链接会被渲染成一条普通链接。显式 `![]()` 语法
    不受影响，但不能指望模型每次都规规矩矩写成图片语法。
    """
    stem, _, ext = (name or "").strip().partition(".")
    if not stem or len(stem) > 40 or not all(c in "0123456789abcdef" for c in stem):
        return None
    if not ext.isalnum() or len(ext) > 5:
        return None
    p = _SHOTS_DIR / f"{stem}.{ext.lower()}"
    return p if p.exists() else None


def _prune_shots() -> None:
    try:
        files = sorted(_SHOTS_DIR.glob("*.*"), key=lambda p: p.name)
        for p in files[:-_KEEP_SHOTS]:
            p.unlink(missing_ok=True)
    except Exception:
        logger.debug("_prune_shots 失败（旁路，已忽略）", exc_info=True)


def store_session_image(raw: bytes) -> tuple[str, int]:
    """把一张图存进会话图库，返回 (可直接写进 markdown 的站内地址, 字节数)。

    校验放在这里而不是调用方：这是**唯一**的入口，堵在入口才堵得住。
    """
    if not raw:
        raise ValueError("文件是空的")
    if len(raw) > _MAX_SHOT_BYTES:
        raise ValueError(f"图片过大（{len(raw) // 1024 // 1024}MB > 12MB）")
    sniffed = _sniff_image(raw)
    if sniffed is None:
        raise ValueError("这个文件不是图片（按文件头判定；支持 png/jpg/gif/webp/bmp/avif，不收 svg）")
    ext, _mime = sniffed
    name = f"{_new_ref_id()}.{ext}"
    _SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    (_SHOTS_DIR / name).write_bytes(raw)
    _prune_shots()
    return f"/api/assistant/session-image/{name}", len(raw)


# ── 会话附件的原件 ──────────────────────────────────────────────────────────
#
# 抽出来的正文进了会话存档（模型看的是那个），但**原件也得留一份**：用户回头翻
# 记录时要能把当初传的那份 PDF 下回来。存档里只有文字的话，"我上传过一份报价单"
# 就只剩一个文件名，点不开。
_FILES_DIR: Path = STUDIO_ROOT.parent / "session-files"
_MAX_SESSION_FILE_BYTES = 10 * 1024 * 1024
_KEEP_SESSION_FILES = 4000


def _session_file(name: str) -> Path | None:
    """`<hex-id>.<ext>` → 盘上的文件。**只认自己发的名字**，杜绝路径穿越。"""
    stem, _, ext = (name or "").strip().partition(".")
    if not stem or len(stem) > 40 or not all(c in "0123456789abcdef" for c in stem):
        return None
    if ext and (not ext.isalnum() or len(ext) > 8):
        return None
    p = _FILES_DIR / (f"{stem}.{ext.lower()}" if ext else stem)
    return p if p.exists() else None


def store_session_file(raw: bytes, filename: str) -> str:
    """存一份会话附件原件，返回站内下载地址。"""
    if len(raw) > _MAX_SESSION_FILE_BYTES:
        raise ValueError("文件过大")
    ext = "".join(ch for ch in Path(filename or "").suffix.lstrip(".").lower() if ch.isalnum())[:8]
    name = f"{_new_ref_id()}{('.' + ext) if ext else ''}"
    _FILES_DIR.mkdir(parents=True, exist_ok=True)
    (_FILES_DIR / name).write_bytes(raw)
    try:
        files = sorted(_FILES_DIR.glob("*"), key=lambda p: p.name)
        for old in files[:-_KEEP_SESSION_FILES]:
            old.unlink(missing_ok=True)
    except Exception:
        logger.debug("会话附件清理失败（旁路，已忽略）", exc_info=True)
    return f"/api/assistant/session-file/{name}"


def session_file_download(name: str, filename: str = "", *, uid: object = None) -> tuple[Path, str]:
    """把当初传的那份原件下回来，返回 (路径, 下载时显示的文件名)。

    **一律强制下载，绝不 inline 渲染。** 这里存的是用户上传的任意文件，其中可能有
    .html/.svg 这类同源就能执行脚本的东西；让浏览器直接打开它等于在自己的域上执行
    别人的内容。`application/octet-stream` + Content-Disposition: attachment 两道
    一起上，浏览器就只会存盘。
    """
    if name.startswith("u-"):
        from app.services import file_uploads

        return file_uploads.original(uid, name), file_uploads.display_name(filename or name)
    path = _session_file(name)
    if path is None:
        raise ServiceError(404, "附件不存在或已过期")
    # 下载时用回原来的文件名（前端传过来），但**只取基名**：带路径的名字会被
    # 某些客户端当成目录写下去。
    shown = Path(filename or path.name).name[:120] or path.name
    return path, shown


def session_image(name: str) -> tuple[Path, str]:
    """取回 agent 夹在回答里的那张图。

    鉴权是 cookie（见 core/security.require_user），所以正文里的 `<img src>`
    同源请求会自动带上 —— 不需要前端做任何事。
    """
    path = _shot_file(name)
    if path is None:
        raise ServiceError(404, "图片不存在或已过期")
    raw = path.read_bytes()[:16]
    sniffed = _sniff_image(raw)
    # 落盘时已经验过一次，这里再验一次是防"盘上的文件被换掉了"：这个出口是同源的，
    # 端出一个不是图片的东西代价太大，多读 16 字节换这个确定性很划算。
    mime = sniffed[1] if sniffed else "application/octet-stream"
    return path, mime


@lru_cache(maxsize=150)
def _summary(path: Path, modified: int, length: int) -> dict | None:
    # 旧本机回执可能内嵌原图。只缓存小字段，列表不传原图、密钥、来源凭据或错误堆栈。
    j = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(j, dict) or not isinstance(j.get("owner"), str):
        return None
    remote = path.stem.startswith("remote_")
    task = j.get("id") if remote else path.stem
    if not isinstance(task, str) or not task:
        return None
    if remote:
        if path != _receipt(task) or not j.get("provider"):
            return None
    elif not re.fullmatch(r"(draw|edit|sync)_[0-9a-f]{16}", task):
        return None
    images = j.get("images") or []
    if not isinstance(images, list) or not all(isinstance(u, str) for u in images):
        return None
    preview = next((u for u in images if re.fullmatch(r"/api/assistant/session-image/[\w.-]+", u)), "")
    stamp = float(j.get("ts") or modified / 1e9)
    if not 0 < stamp < 253402300800:
        return None
    return {
        "owner": j["owner"], "task_id": task, "ts": stamp, "status": str(j.get("status") or "unknown")[:30],
        "size": str(j.get("size") or "")[:30], "prompt": str(j.get("prompt") or "")[:240],
        "count": len(images), "preview": preview, "remote": remote,
    }


def image_history(owner: str, offset: int = 0, limit: int = 8) -> dict:
    if not owner or owner != _owner():
        raise ServiceError(403, "无法核实作图账号")
    rows = []
    for path in _JOBS_DIR.glob("*.json"):
        try:
            if path.is_symlink():
                continue
            stat = path.stat()
            row = _summary(path, stat.st_mtime_ns, stat.st_size)
            if row and row["owner"] == owner:
                rows.append({k: v for k, v in row.items() if k != "owner"})
        except (ValueError, TypeError, OSError, OverflowError):
            continue  # 损坏或正被替换的单个文件不影响其他记录
    rows.sort(key=lambda r: (r["ts"], r["task_id"]), reverse=True)
    return {"items": rows[offset:offset+limit], "total": len(rows)}


async def image_status(task_id: str) -> dict:
    # Local image jobs (image-to-image edit + synchronous text-to-image) are
    # tracked in-process, with a disk fallback so a completed result survives a
    # backend restart and an interrupted job reports a clear message.
    if task_id.startswith(("edit_", "sync_", "draw_")) or task_id in _EDIT_JOBS:
        j = _EDIT_JOBS.get(task_id) or _load_job(task_id)
        if not j:
            # 回执过期、写盘失败与未提交无法区分，不建议重发可能计费的请求。
            if re.fullmatch(r"(edit|sync|draw)_[0-9a-f]{16}", task_id):
                return {"status": "unknown", "progress": 0, "images": [], "error": _UNCONFIRMED}
            return {"status": "failed", "progress": 0, "images": [], "error": "作图任务编号无效，请核对原编号"}
        _require_owner(j)
        running = j["status"] == "running"
        return {"status": "processing" if running else j["status"],
                "progress": 50 if running else 100, "images": j["images"], "error": j["error"]}
    proof = _remote_proof(task_id)
    ic = _im.require()
    if _provider(ic) != proof.get("provider"):
        raise ServiceError(409, "作图账号或来源已切换，请先核对原账号的任务回执")
    if proof.get("status") == "completed" and proof.get("images"):
        return {"status": "completed", "progress": 100, "images": proof["images"], "error": None}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=30)) as c:
            r = await c.get(f"{ic['base_url']}/tasks/{quote(task_id, safe='')}",
                            headers={"Authorization": f"Bearer {ic['api_key']}"})
        if not 200 <= r.status_code < 300:
            if r.status_code < 400:
                raise ServiceError(502, _UNCONFIRMED)
            code = 403 if r.status_code == 401 else r.status_code
            raise ServiceError(code, f"查询作图回执失败（HTTP {r.status_code}），请核对原任务")
        payload = r.json()
        if payload.get("error") or payload.get("ok") is False:
            raise ServiceError(502, _UNCONFIRMED)
        data = payload.get("data", {}) or {}
        status = str(data.get("status") or "").lower()
        if data.get("error") and status == "completed":
            status = "partial"
        progress = data.get("progress", 0)
        images = _images((data.get("result") or {}).get("images") or [])
    except ServiceError:
        raise
    except Exception:
        raise ServiceError(502, _UNCONFIRMED) from None
    current = _remote_proof(task_id)
    if any(proof.get(k) != current.get(k) for k in ("owner", "provider", "count")):
        raise ServiceError(409, _UNCONFIRMED)
    err = None
    if status == "completed" and images:
        if len(images) < proof.get("count", 1):
            status, err = "partial", "只收到部分图片，请核对回执"
    elif status in ("failed", "error", "cancelled", "canceled", "partial"):
        err = "服务商未完成作图，请核对原任务"
    elif status not in ("queued", "processing", "pending", "running", "in_progress", "submitted", "waiting"):
        status, err = "unknown", _UNCONFIRMED
    # 只保留已确认的终态。重启后的历史列表不向供应商发请求。
    if status in ("completed", "partial", "failed", "error", "cancelled", "canceled") and current == proof:
        path = _receipt(task_id)
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            snapshot = dict(proof, id=task_id, ts=proof.get("ts") or path.stat().st_mtime,
                            status=status, images=images, error=err)
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            logger.warning("未能保存作图结果，请及时下载原图")
        finally:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)
    return {"status": status, "progress": progress, "images": images, "error": err}


def image_ready() -> bool:
    return _im.ready()


def media_dir(kind: str) -> Path:
    """会话媒体的落盘目录：``image`` = Agent 回答里的图，``file`` = 会话附件原件。"""
    return _SHOTS_DIR if kind == "image" else _FILES_DIR
