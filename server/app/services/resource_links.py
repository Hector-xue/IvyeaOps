"""在读取层归档已删除项目的资源，保留原始溯源信息和文件，不回写旧任务。"""
from contextlib import closing
import sqlite3
from app.core.config import settings


def _ids(name, sql):
    path = settings.data_dir / name
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
        return [r[0] for r in c.execute(sql) if r[0]]


def active(items):
    if not any(item.get("project_id") for item in items):
        return items
    ids = set(_ids("listing.sqlite3", "SELECT id FROM listing_projects"))
    for item in items:
        if item.get("project_id") and item["project_id"] not in ids:
            item.update(archived_project_id=item["project_id"], project_id="", archived=True)
    return items


def summary():
    ids = set(_ids("listing.sqlite3", "SELECT id FROM listing_projects"))
    return {
        "images": sum(x not in ids for x in _ids("image_workspace.sqlite3", "SELECT project_id FROM workspace_images")),
        "copy": sum(x not in ids for x in _ids("listing_copy_jobs.sqlite3", "SELECT project_id FROM copy_jobs")),
    }
