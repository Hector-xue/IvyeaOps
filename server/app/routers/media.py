"""视频给智能体看：上传 → 后台抽帧 / 看画面 / 转写 → 一份「视频档案」。逻辑在 services/video_digest。

上传按块写盘（最大 300MB，不整段读进内存）；处理在后台跑，前端轮询进度。只有上传的人（或管理员）能取。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.core.security import require_user_info
from app.services import file_preview, video_digest as vd

logger = logging.getLogger("ivyea.routers.media")
router = APIRouter()
_TASKS: set[asyncio.Task] = set()


def _who(info: Dict[str, Any]) -> str:
    return str(info.get("email") or info.get("id") or "")


def _job(vid: str, info: Dict[str, Any]) -> vd.Job:
    job = vd.load(vid) if vd.valid_id(vid) else None
    if job is None or (info.get("role") != "admin" and job.owner != _who(info)):
        raise HTTPException(status_code=404, detail="找不到这段视频（超过 7 天的会自动清掉）")
    return job


def view(job: vd.Job) -> Dict[str, Any]:
    m = job.meta or {}
    return {
        "id": job.id, "name": job.name, "status": job.status, "step": job.step, "error": job.error,
        "duration": m.get("duration", 0), "width": m.get("width", 0), "height": m.get("height", 0),
        "has_audio": m.get("has_audio", False),
        "frames": [{"t": f["t"], "url": f"/api/media/video/{job.id}/frame/{f['i']}"} for f in m.get("frames") or []],
        "transcript_chars": len(m.get("transcript") or ""),
        "transcriber": m.get("transcriber", ""),
        "asr_note": m.get("asr_note", ""),
        "look_error": m.get("look_error", ""),
        "dossier": m.get("dossier", ""),
        "source_url": f"/api/media/video/{job.id}/source",
    }


@router.post("/video")
async def upload_video(file: UploadFile = File(...), info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    name = file.filename or "视频"
    ext = file_preview.ext_of(name)
    if ext not in vd.VIDEO_EXT and not str(file.content_type or "").startswith("video/"):
        raise HTTPException(status_code=415, detail=f"「{name}」不像视频文件（支持 {', '.join(sorted(vd.VIDEO_EXT))}）")
    if not vd.ffmpeg_exe():
        raise HTTPException(status_code=501, detail="这台机器上没有 ffmpeg，看不了视频。装上 imageio-ffmpeg 或系统 ffmpeg 后再试")
    job = vd.new_job(name, _who(info))
    dst = vd.job_dir(job.id) / f"source.{ext if ext in vd.VIDEO_EXT else 'mp4'}"
    size = 0
    try:
        with dst.open("wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > vd.MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="视频太大了，最大 300MB。剪短一点或压缩后再传")
                f.write(chunk)
    except HTTPException:
        import shutil

        shutil.rmtree(vd.job_dir(job.id), ignore_errors=True)
        raise
    if size == 0:
        raise HTTPException(status_code=400, detail="文件是空的")
    task = asyncio.create_task(vd.run(job))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return view(job)


@router.get("/video/{vid}")
def video_status(vid: str, info: Dict[str, Any] = Depends(require_user_info)) -> Dict[str, Any]:
    return view(_job(vid, info))


@router.get("/video/{vid}/frame/{i}")
def video_frame(vid: str, i: int, info: Dict[str, Any] = Depends(require_user_info)) -> FileResponse:
    _job(vid, info)
    p = vd.frame_path(vid, i)
    if not p.exists():
        raise HTTPException(status_code=404, detail="没有这一帧")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/video/{vid}/source")
def video_source(vid: str, info: Dict[str, Any] = Depends(require_user_info)) -> FileResponse:
    _job(vid, info)
    p = vd.source_path(vid)
    if p is None:
        raise HTTPException(status_code=404, detail="原视频不见了")
    mime = file_preview.inline_mime(p.name) or "video/mp4"
    return FileResponse(p, media_type=mime, headers=file_preview.INLINE_HEADERS)
