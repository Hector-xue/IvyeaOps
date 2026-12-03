"""ASIN 审计 / 广告搜索词审计的任务目录。

历史包袱：两个审计的任务数据原来落在 ``~/.hermes/ivyea-ops-data/{amazon-audits,ad-audits}``
（最初交给 hermes 跑时定的位置，去 hermes 之后一直没挪）。存的是 IvyeaOps 自己的数据，
却放在别的工具的目录里 —— 备份、Docker 挂卷都要多记一处。现在归位到 ``data_dir``，
和其余所有数据放在一起。

迁移照 ``skill_paths`` 的做法（同样的坑那边都踩过）：
  - **复制不移动**：旧目录原样留着当备份。
  - **靠标记文件判断迁过没有**，不靠目标空不空。
  - 旧位置跟随 ``HERMES_HOME``（默认 ``~/.hermes``）：测试把它指到临时目录，
    不会把真实历史搬进测试目录。
  - 显式用环境变量指定了目录的，不做迁移。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from app.core import skill_paths
from app.core.config import settings

logger = logging.getLogger("ivyea.core.audit_paths")

LEGACY_DATA_ROOT: Path = skill_paths._LEGACY_HOME / "ivyea-ops-data"


def audit_root(name: str, env: str) -> Path:
    """任务目录：env 指定的优先；否则 ``{data_dir}/{name}``，并把旧目录里的历史补过来（幂等）。"""
    explicit = os.getenv(env)
    if explicit:
        root = Path(explicit)
    else:
        root = Path(os.getenv("IVYEA_OPS_DATA_DIR") or settings.data_dir) / name
        try:
            n = skill_paths._migrate_one(LEGACY_DATA_ROOT / name, root)
            if n:
                logger.info("已把 %s 的 %d 个文件复制到 %s（旧目录保留）", LEGACY_DATA_ROOT / name, n, root)
        except Exception:  # noqa: BLE001 — 迁移失败不该让启动挂掉；下次启动还会再补
            logger.warning("迁移 %s 失败（下次启动再试）", name, exc_info=True)
    root.mkdir(parents=True, exist_ok=True)
    return root
