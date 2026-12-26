"""Synthetic old session from the application's own schema and projection. No app startup."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import posixpath
import sqlite3
from types import ModuleType

source = Path("server/app/agents")


def capture(file, names, **imports):
    tree = ast.parse((source / file).read_text(encoding="utf-8"))
    module = ModuleType("synthetic_qa")
    module.__dict__.update(imports)
    selected = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in names:
            selected.append(node)
        if isinstance(node, ast.FunctionDef) and node.name in names:
            selected.append(node)
    exec(compile(ast.Module(body=selected, type_ignores=[]), file, "exec"), module.__dict__)
    assert all(hasattr(module, name) for name in names)
    return module


schema = capture("db.py", {"_PROJECTS_TABLE", "_SESSIONS_TABLE"})
providers = capture("overview.py", {"DRIVEN"})
repos = capture(
    "repos.py",
    {"_SESSION_COLS", "_PROJECT_COLS", "normalize_project_path", "get_project_paths",
     "get_sessions_by_project_path_page", "count_sessions_by_project_path"},
    posixpath=posixpath,
)
service = capture(
    "project_service.py",
    {"_DEFAULT_PAGE", "_MAX_PAGE", "_clamp_page", "_display_name", "_bucket_sessions", "_project_item"},
    repos=repos,
)
db = sqlite3.connect(":memory:")
db.row_factory = sqlite3.Row
try:
    db.execute(schema._PROJECTS_TABLE)
    db.execute(schema._SESSIONS_TABLE)
    db.execute("INSERT INTO projects(project_id, project_path, custom_project_name) VALUES ('qa', '/qa-fixture', 'QA')")
    db.execute("""INSERT INTO sessions(session_id,project_path,provider,custom_name,created_at,updated_at)
       VALUES ('qa-legacy','/qa-fixture','cursor','synthetic','2026-01-01 00:00:00','2026-01-01 00:00:00')""")
    project = service._project_item(db, repos.get_project_paths(db)[0], include_archived=False)
    assert project["sessions"] == []
    assert [s["id"] for s in project["cursorSessions"]] == ["qa-legacy"]
    assert "cursor" not in providers.DRIVEN
    print(json.dumps({"driven": providers.DRIVEN, "project": project}, indent=2))
finally:
    db.close()
