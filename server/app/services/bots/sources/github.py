"""GitHub issue 当任务来源：带某个标签的开着的 issue → 工作单；做完在 issue 下评论结果、换成「做完」标签。

走本机的 ``gh`` 命令行（登录态由它管，ops 不存 GitHub 令牌）。所有调用收在 :func:`_gh`，测试替换它。
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from typing import Any

from .base import Field, Item, SourceError

_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _gh(args: list[str], timeout: float = 60.0) -> str:
    gh = shutil.which("gh")
    if not gh:
        raise SourceError("本机没装 GitHub 命令行（gh），装好并 gh auth login 后再试")
    try:
        r = subprocess.run([gh, *args], capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                           check=False)
    except subprocess.TimeoutExpired as exc:
        raise SourceError(f"gh 超过 {int(timeout)} 秒没回") from exc
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip()[:300]
        if "auth login" in msg or "not logged" in msg.lower():
            raise SourceError("gh 没登录：在服务器终端运行 gh auth login")
        raise SourceError(f"gh 出错：{msg}")
    return r.stdout


class GitHubAdapter:
    kind = "github"
    label = "GitHub issue"
    fields = [
        Field("repo", "仓库", required=True, hint="owner/name"),
        Field("label", "带这个标签的 issue 才接", "bot"),
        Field("done_label", "做完换成这个标签", "bot-done"),
    ]

    def check(self, cfg: dict[str, Any]) -> dict[str, Any]:
        repo = str(cfg.get("repo") or "").strip().removeprefix("https://github.com/").strip("/")
        if not _REPO.match(repo):
            raise SourceError("仓库写成 owner/name")
        label = str(cfg.get("label") or "bot").strip()[:50]
        done = str(cfg.get("done_label") or "bot-done").strip()[:50]
        if not label:
            raise SourceError("要写一个标签：只接带这个标签的 issue（不然仓库里所有 issue 都会变成工作单）")
        return {"repo": repo, "label": label, "done_label": done}

    async def fetch(self, cfg: dict[str, Any], limit: int) -> list[Item]:
        out = await asyncio.to_thread(_gh, ["issue", "list", "-R", cfg["repo"], "--label", cfg["label"], "--state", "open",
                                            "--json", "number,title,body,author,url", "--limit", str(limit)])
        try:
            rows = json.loads(out or "[]")
        except ValueError as exc:
            raise SourceError("gh 返回的不是 JSON") from exc
        items = []
        for r in rows if isinstance(rows, list) else []:
            a = r.get("author") or {}
            items.append(Item(ref=str(r.get("number")), title=str(r.get("title") or ""), body=str(r.get("body") or ""),
                              author=str(a.get("name") or a.get("login") or ""), author_id=str(a.get("login") or ""),
                              url=str(r.get("url") or "")))
        return items

    async def started(self, cfg: dict[str, Any], item_ref: str, mission: dict[str, Any]) -> None:
        await asyncio.to_thread(_gh, ["issue", "comment", item_ref, "-R", cfg["repo"], "--body",
                                      f"IvyeaOps Bot 接了这个 issue（工作单 {mission['id']}），做完会在这里回复结果。"])

    async def writeback(self, cfg: dict[str, Any], item_ref: str, text: str, ok: bool) -> None:
        await asyncio.to_thread(_gh, ["issue", "comment", item_ref, "-R", cfg["repo"], "--body", text[:60000]])
        if ok and cfg.get("done_label"):
            try:
                await asyncio.to_thread(_gh, ["issue", "edit", item_ref, "-R", cfg["repo"], "--add-label", cfg["done_label"],
                                              "--remove-label", cfg["label"]])
            except SourceError:
                # 仓库里还没有「做完」这个标签：评论已经回了，换标签失败不算失败（去掉原标签免得被再接一次）
                await asyncio.to_thread(_gh, ["issue", "edit", item_ref, "-R", cfg["repo"], "--remove-label", cfg["label"]])
