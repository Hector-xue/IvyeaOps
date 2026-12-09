"""前端交付链路的守卫测试：分块加载失败 + 跨境加载慢（2026-12-08）。

现象：ops.ivyea.com 时不时整页报「Failed to fetch dynamically imported module」，
登录页加载慢。根因有四条，这里每条一个守卫，防止被无意改回去：

1. 构建清空 dist → 开着旧页面的人要的旧哈希分块 404。
2. React.lazy 缓存失败结果 → 错误页的「重试」永远无效，网络抖一下就得手动刷新。
3. /assets/* 没有缓存头 → 每次打开都要跨境逐个 304 往返。
4. nginx 没开 gzip → 首屏 1.3MB 原样跨境传输；但 gzip 绝不能碰 text/event-stream。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
CLIENT_SRC = ROOT / "client" / "src"


def test_hashed_assets_cached_forever_but_404_not(tmp_path):
    from app.main import _HashedAssets

    (tmp_path / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    app = FastAPI()
    app.mount("/assets", _HashedAssets(directory=tmp_path), name="assets")
    client = TestClient(app)

    ok = client.get("/assets/index-abc123.js")
    assert ok.status_code == 200
    assert ok.headers["cache-control"] == "public, max-age=31536000, immutable"

    # 老访客带着 ETag 来问：304 也要带上长缓存，让它顺势升级
    revalidate = client.get("/assets/index-abc123.js", headers={"If-None-Match": ok.headers["etag"]})
    assert revalidate.status_code == 304
    assert "immutable" in revalidate.headers.get("cache-control", "")

    # 404 绝不能被长缓存：构建中途被请求过一次的文件会一直坏下去
    missing = client.get("/assets/missing-zzz.js")
    assert missing.status_code == 404
    assert "immutable" not in missing.headers.get("cache-control", "")


def test_no_raw_react_lazy_in_client():
    """所有按需加载都要走 lib/lazyRetry（失败会重试 + 自动刷新一次）。"""
    offenders = []
    for p in CLIENT_SRC.rglob("*.ts*"):
        if p.name == "lazyRetry.ts":
            continue
        text = p.read_text(encoding="utf-8")
        for i, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith(("//", "*", "/*")):
                continue
            if re.search(r"(?<![\w.])lazy\(", line) or re.search(r"React\.lazy\(", line):
                offenders.append(f"{p.relative_to(ROOT)}:{i}: {stripped}")
    assert not offenders, "请改用 lazyRetry（client/src/lib/lazyRetry.ts）：\n" + "\n".join(offenders)


def test_build_keeps_old_chunks_and_prunes():
    vite = (ROOT / "client" / "vite.config.ts").read_text(encoding="utf-8")
    assert re.search(r"emptyOutDir:\s*false", vite), "构建不能清空 dist，否则旧标签页的分块会 404"
    pkg = json.loads((ROOT / "client" / "package.json").read_text(encoding="utf-8"))
    assert "prune-old-assets.mjs" in pkg["scripts"]["build"], "不清空 dist 就必须在构建后清理旧分块"
    assert (ROOT / "client" / "scripts" / "prune-old-assets.mjs").is_file()


def test_nginx_template_gzip_never_touches_sse():
    conf = (ROOT / "deploy" / "nginx" / "ivyea-ops.conf.template").read_text(encoding="utf-8")
    assert re.search(r"^\s*gzip on;", conf, re.M)
    types = re.search(r"^\s*gzip_types([^;]*);", conf, re.M)
    assert types, "开了 gzip 就要显式列 gzip_types"
    assert "application/javascript" in types.group(1) and "text/css" in types.group(1)
    assert "event-stream" not in types.group(1), "gzip 会把流式输出憋住"
