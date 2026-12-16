"""视频 → 智能体看得懂的东西：关键帧（带时间点）+ 每段画面在讲什么 + 语音转写，合成一份「视频档案」。

为什么不是「把视频直接丢给模型」：能原生吃视频的模型很少，全局智能体换成谁都得能用。
所以在 ops 这边拆：ffmpeg 抽帧和音轨 → 帧走 ``vision_router.see``（全局智能体能看图就它看，否则看图模型）→
音轨走转写接口 → 拼成一段带时间点的文字。任何一家智能体拿到这段文字都「看过」这段视频；
收图片附件的（IvyeaAgent）另外带关键帧原图。

ffmpeg 从哪来：``IVYEA_FFMPEG`` 环境变量 > ``imageio-ffmpeg``（pip 包自带各平台的二进制）> 系统 PATH。
都没有就明说，不悄悄跳过。

转写按「系统配置里哪个模型槽配了哪家的 Key」自动挑（:data:`TRANSCRIBERS` 的顺序），不让用户另填；
一家都没有就只看画面，档案里写明「没有转写」。

叶子模块：只依赖 vision_router、quota.keys、settings；不碰任何页面或业务。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from app.services.agent_backends.media import MAX_IMAGES

logger = logging.getLogger("ivyea.services.video_digest")

VIDEO_EXT = {"mp4", "mov", "m4v", "webm", "mkv", "avi", "3gp", "ogv", "flv", "wmv", "mpeg", "mpg"}
MAX_UPLOAD_BYTES = 300 * 1024 * 1024
MAX_FRAMES = 12
FRAME_WIDTH = 768
#: 场景检测要把整段解码一遍；太长的视频只按时间均匀取
SCENE_SCAN_MAX_S = 15 * 60
#: 转写最多送多长的音频（超出部分在档案里写明没转）
ASR_MAX_S = 30 * 60
#: 一次看图最多几帧：跟各家后端一次最多收几张图走（agent_backends.media.MAX_IMAGES）。
#: 写死 6 时生产实测每批只到了 4 张，模型说「时间点对不上」。
FRAMES_PER_LOOK = MAX_IMAGES
#: 短于这个长度的视频，时间点写到十分之一秒（几秒的片子按整秒写会出现两个「00:02」）
FINE_CLOCK_S = 120
KEEP_DAYS = 7

#: 会转写的厂商（OpenAI 兼容 /audio/transcriptions），按顺序挑第一家配了 Key 的
TRANSCRIBERS: tuple[tuple[str, str, str], ...] = (
    ("siliconflow", "FunAudioLLM/SenseVoiceSmall", "SiliconFlow"),
    ("openai", "whisper-1", "OpenAI"),
    ("groq", "whisper-large-v3", "Groq"),
)

StepFn = Callable[[str], None]


class VideoError(RuntimeError):
    """给用户看的一句话。"""


# ── ffmpeg ──────────────────────────────────────────────────────────────────

def ffmpeg_exe() -> Optional[str]:
    env = os.environ.get("IVYEA_FFMPEG", "").strip()
    if env and Path(env).exists():
        return env
    try:
        import imageio_ffmpeg  # type: ignore

        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and Path(p).exists():
            return p
    except Exception:  # noqa: BLE001 —— 没装这个包就看 PATH
        logger.debug("imageio-ffmpeg 不可用，退回系统 PATH", exc_info=True)
    return shutil.which("ffmpeg")


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    exe = ffmpeg_exe()
    if not exe:
        raise VideoError("这台机器上没有 ffmpeg，看不了视频。装上 imageio-ffmpeg（pip install imageio-ffmpeg）或系统 ffmpeg 后再试")
    from app.core.proc import no_window_kwargs  # Windows 上不弹黑框

    return subprocess.run([exe, "-hide_banner", "-nostdin", *args], capture_output=True, timeout=timeout,
                          **no_window_kwargs())


# ── 纯函数（有测试钉着）──────────────────────────────────────────────────────

_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VID = re.compile(r"Stream #\S+.*?Video:.*?(\d{2,5})x(\d{2,5})")
_FPS = re.compile(r"(\d+(?:\.\d+)?)\s*fps")
_PTS = re.compile(r"pts_time:(\d+(?:\.\d+)?)")


def parse_probe(stderr: str) -> dict[str, Any]:
    """``ffmpeg -i`` 的输出 → 时长 / 宽高 / 帧率 / 有没有音轨 / 有没有画面。"""
    out: dict[str, Any] = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "has_audio": False, "has_video": False}
    m = _DUR.search(stderr)
    if m:
        out["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in stderr.splitlines():
        if "Video:" in line and "Stream #" in line:
            out["has_video"] = True
            v = _VID.search(line)
            if v and not out["width"]:
                out["width"], out["height"] = int(v.group(1)), int(v.group(2))
            f = _FPS.search(line)
            if f and not out["fps"]:
                out["fps"] = float(f.group(1))
        if "Audio:" in line and "Stream #" in line:
            out["has_audio"] = True
    return out


def parse_scene_times(stderr: str) -> list[float]:
    return sorted({round(float(x), 2) for x in _PTS.findall(stderr)})


def pick_times(duration: float, scenes: list[float], n: int = MAX_FRAMES) -> list[float]:
    """挑出要截的时间点：开头一帧 + 场景切换（彼此至少隔开一段）+ 不够时按时间均匀补，最多 n 个。

    场景切换说明画面变了，优先；但一段长镜头没有切换也得看到后半段，所以用均匀点补齐。
    """
    if duration <= 0:
        return [0.0]
    n = max(1, n)
    gap = max(duration / (n * 2), 0.5)
    first = min(0.5, duration / 2)
    chosen: list[float] = [first]

    def ok(t: float) -> bool:
        return 0 <= t < duration and all(abs(t - c) >= gap for c in chosen)

    for t in sorted(scenes):
        if len(chosen) >= n:
            break
        if ok(t + 0.3):          # 切换那一瞬常是过渡帧，往后挪一点
            chosen.append(round(t + 0.3, 2))
    step = duration / n
    i = 0
    while len(chosen) < n and i < n * 4:
        t = round(step * (i + 0.5), 2)
        if ok(t):
            chosen.append(t)
        i += 1
    return sorted(chosen)[:n]


def clock(t: float, fine: bool = False) -> str:
    if fine:
        t = max(0.0, round(t, 1))
        return f"{int(t) // 60:02d}:{t % 60:04.1f}"
    t = max(0, int(round(t)))
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60:02d}:{t % 60:02d}"


def dossier_text(name: str, meta: dict[str, Any]) -> str:
    """拼给智能体的那份「视频档案」。每一句都来自程序量出来的或看图 / 转写的原文，不加推断。"""
    lines = [f"【视频档案】{name}",
             f"时长 {clock(meta.get('duration') or 0)}"
             + (f"，画面 {meta['width']}×{meta['height']}" if meta.get("width") else "")
             + ("，有声音" if meta.get("has_audio") else "，没有音轨")]
    frames = meta.get("frames") or []
    fine = (meta.get("duration") or 0) < FINE_CLOCK_S
    if frames:
        lines.append(f"抽了 {len(frames)} 帧，时间点：" + "、".join(clock(f["t"], fine) for f in frames))
    lines.append("")
    lines.append("## 画面（按时间）")
    lines.append(meta.get("look") or f"（没看成画面：{meta.get('look_error') or '原因未知'}）")
    lines.append("")
    lines.append("## 说了什么（语音转写）")
    if meta.get("transcript"):
        lines.append(f"（由 {meta.get('transcriber') or '转写接口'} 转写"
                     + (f"，只转了前 {clock(ASR_MAX_S)}" if meta.get("asr_cut") else "") + "）")
        lines.append(meta["transcript"])
    else:
        lines.append(f"（没有转写：{meta.get('asr_note') or '原因未知'}）")
    for note in meta.get("notes") or []:
        lines.append(f"注：{note}")
    return "\n".join(lines).strip()


# ── 存储 ─────────────────────────────────────────────────────────────────────

def root() -> Path:
    from app.core.config import settings

    p = Path(settings.data_dir) / "uploads" / "video"
    p.mkdir(parents=True, exist_ok=True)
    return p


def valid_id(vid: str) -> bool:
    return bool(re.fullmatch(r"v[0-9a-f]{12}", vid or ""))


def job_dir(vid: str) -> Path:
    if not valid_id(vid):
        raise VideoError("视频编号不对")
    return root() / vid


def sweep(keep_days: int = KEEP_DAYS) -> int:
    """删掉放了超过 keep_days 天的视频（原片 + 帧 + 档案）。返回删了几个。"""
    cut = time.time() - keep_days * 86400
    n = 0
    for d in root().iterdir():
        try:
            if d.is_dir() and valid_id(d.name) and d.stat().st_mtime < cut:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
        except OSError:
            continue
    return n


@dataclass
class Job:
    id: str
    name: str
    owner: str
    status: str = "queued"          # queued | running | done | failed
    step: str = "排队中"
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    def save(self) -> None:
        d = job_dir(self.id)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(self.__dict__, ensure_ascii=False), encoding="utf-8")
        tmp.replace(d / "job.json")


def new_job(name: str, owner: str) -> Job:
    sweep()
    job = Job(id="v" + uuid.uuid4().hex[:12], name=(name or "视频")[:160], owner=owner)
    job.save()
    return job


def load(vid: str) -> Optional[Job]:
    try:
        raw = json.loads((job_dir(vid) / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, VideoError):
        return None
    return Job(**{k: raw.get(k) for k in Job.__dataclass_fields__ if k in raw})


def source_path(vid: str) -> Optional[Path]:
    d = job_dir(vid)
    for p in d.glob("source.*"):
        return p
    return None


def frame_path(vid: str, i: int) -> Path:
    return job_dir(vid) / "frames" / f"f{i:03d}.jpg"


# ── 处理 ─────────────────────────────────────────────────────────────────────

def probe(path: Path) -> dict[str, Any]:
    r = _run(["-i", str(path)], timeout=60)
    meta = parse_probe(r.stderr.decode("utf-8", "replace"))
    if not meta["has_video"] and not meta["has_audio"]:
        raise VideoError("读不出这个文件里的画面和声音，可能不是视频或已损坏")
    return meta


def scene_times(path: Path, duration: float) -> list[float]:
    if duration > SCENE_SCAN_MAX_S:
        return []
    try:
        r = _run(["-i", str(path), "-vf", "select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"],
                 timeout=max(60.0, duration * 2))
    except (subprocess.TimeoutExpired, VideoError):
        return []
    return parse_scene_times(r.stderr.decode("utf-8", "replace"))


def grab_frames(path: Path, vid: str, times: list[float]) -> list[dict[str, Any]]:
    out_dir = job_dir(vid) / "frames"
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, t in enumerate(times):
        dst = frame_path(vid, i)
        r = _run(["-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", f"scale='min({FRAME_WIDTH},iw)':-2",
                  "-q:v", "4", "-y", str(dst)], timeout=60)
        if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
            frames.append({"i": i, "t": t})
    return frames


def extract_audio(path: Path, vid: str, duration: float) -> tuple[Optional[Path], bool]:
    dst = job_dir(vid) / "audio.mp3"
    cut = duration > ASR_MAX_S
    args = ["-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k"]
    if cut:
        args += ["-t", str(ASR_MAX_S)]
    r = _run([*args, "-y", str(dst)], timeout=max(120.0, duration))
    if r.returncode != 0 or not dst.exists() or dst.stat().st_size < 1024:
        return None, cut
    return dst, cut


def transcribers() -> list[tuple[str, str, str, str]]:
    """[(厂商, 模型, 显示名, Key)]：系统配置里配了 Key 的会转写的厂商，按 TRANSCRIBERS 顺序。"""
    from app.services.quota.keys import api_keys

    out = []
    for vendor, model, label in TRANSCRIBERS:
        keys = api_keys(vendor)
        if keys:
            out.append((vendor, model, label, keys[0]))
    return out


def transcriber() -> Optional[tuple[str, str, str, str]]:
    """排在最前的那一家（给界面 / 测试看）。"""
    got = transcribers()
    return got[0] if got else None


async def transcribe(audio: Path) -> tuple[str, str]:
    """(文字, 用的哪家)。一家失败（Key 失效、余额不足、连不上）换下一家；都不行抛 VideoError，列出每家的原因。

    生产实测：排第一的硅基流动 Key 失效（401），以前就直接「没有转写」，后面配好的几家根本没试。
    """
    picked = transcribers()
    if not picked:
        names = "、".join(t[2] for t in TRANSCRIBERS)
        raise VideoError(f"系统配置里没有能转写语音的厂商 Key（{names} 任意一家）")
    errors: list[str] = []
    for vendor, model, label, key in picked:
        try:
            return await _transcribe_with(audio, vendor, model, label, key)
        except VideoError as exc:
            errors.append(str(exc))
    raise VideoError("；".join(errors))


async def _transcribe_with(audio: Path, vendor: str, model: str, label: str, key: str) -> tuple[str, str]:
    from app.services.model_endpoints import PROVIDER_BASE
    import httpx

    url = PROVIDER_BASE[vendor].rstrip("/") + "/audio/transcriptions"
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            with audio.open("rb") as f:
                r = await client.post(url, headers={"Authorization": f"Bearer {key}"},
                                      data={"model": model}, files={"file": (audio.name, f, "audio/mpeg")})
    except httpx.HTTPError as exc:
        raise VideoError(f"{label} 转写连不上：{type(exc).__name__}") from exc
    if r.status_code >= 400:
        raise VideoError(f"{label} 转写失败（HTTP {r.status_code}）：{r.text[:160]}")
    try:
        text = str(r.json().get("text") or "").strip()
    except ValueError:
        text = r.text.strip()
    return text, f"{label} {model}"


def _data_uri(p: Path) -> str:
    import base64

    return "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode("ascii")


async def look(vid: str, frames: list[dict[str, Any]], duration: float = 0.0) -> str:
    """把帧分批交给看图链，按时间点出画面描述。"""
    fine = duration < FINE_CLOCK_S
    from app.services.agent_backends import vision_router

    parts: list[str] = []
    for start in range(0, len(frames), FRAMES_PER_LOOK):
        batch = frames[start:start + FRAMES_PER_LOOK]
        stamps = "、".join(clock(f["t"], fine) for f in batch)
        prompt = (f"这是一段视频按时间顺序抽出的 {len(batch)} 帧，时间点依次是：{stamps}。"
                  "逐帧用一两句话说画面里有什么：人物和动作、屏幕或画面里的文字（照抄）、商品、场景、和上一帧比变了什么。"
                  "每帧一行，格式「[时间点] 描述」。只写看得到的，看不清就说看不清，不要猜。")
        text = ""
        err = ""
        async for src, chunk in vision_router.see(prompt, [_data_uri(frame_path(vid, f["i"])) for f in batch]):
            if src == "error":
                err = chunk
                break
            text += chunk
        if err:
            raise VideoError(err)
        parts.append(text.strip())
    return "\n".join(p for p in parts if p)


async def run(job: Job, step: Optional[StepFn] = None) -> Job:
    """处理一段已经存到 source.* 的视频。每一步都把进度写回 job，失败写原因。"""
    def say(s: str) -> None:
        job.step = s
        job.save()
        if step:
            step(s)

    src = source_path(job.id)
    job.status = "running"
    try:
        if not src:
            raise VideoError("视频文件不见了")
        say("读取视频信息")
        meta = await asyncio.to_thread(probe, src)
        notes: list[str] = []
        if meta["has_video"]:
            say("找画面切换的地方")
            scenes = await asyncio.to_thread(scene_times, src, meta["duration"])
            times = pick_times(meta["duration"], scenes)
            say(f"截 {len(times)} 帧")
            meta["frames"] = await asyncio.to_thread(grab_frames, src, job.id, times)
        else:
            meta["frames"] = []
            notes.append("这个文件只有声音，没有画面")
        if meta["frames"]:
            say(f"看 {len(meta['frames'])} 帧画面")
            try:
                meta["look"] = await look(job.id, meta["frames"], meta.get("duration") or 0.0)
            except VideoError as exc:
                meta["look_error"] = str(exc)
        if meta["has_audio"]:
            say("抽出声音")
            audio, cut = await asyncio.to_thread(extract_audio, src, job.id, meta["duration"])
            meta["asr_cut"] = cut
            if audio is None:
                meta["asr_note"] = "音轨读不出来"
            else:
                say("转写说的话")
                try:
                    meta["transcript"], meta["transcriber"] = await transcribe(audio)
                    if not meta["transcript"]:
                        meta["asr_note"] = "转写结果是空的（可能没人说话，只有音乐或环境声）"
                except VideoError as exc:
                    meta["asr_note"] = str(exc)
        else:
            meta["asr_note"] = "这段视频没有音轨"
        meta["notes"] = notes
        meta["dossier"] = dossier_text(job.name, meta)
        job.meta = meta
        job.status = "done"
        job.step = "看完了"
    except (VideoError, subprocess.TimeoutExpired, OSError) as exc:
        job.status = "failed"
        job.error = str(exc) if isinstance(exc, VideoError) else f"处理视频出错：{type(exc).__name__}"
        job.step = "没看成"
        logger.warning("视频处理失败 %s：%s", job.id, exc)
    job.save()
    return job
