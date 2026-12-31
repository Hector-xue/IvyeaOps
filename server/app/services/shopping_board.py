"""Read-only, local rollups. Rows ordered newest first. Rates are computed by clients from counts."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json

from app.core.errors import ServiceError
from app.services import shopping_storage as store


def stats(rows):
    valid = [s for s in rows if s["ok"]]
    positions = [s["position"] for s in valid if s["position"] is not None]
    return {"valid": len(valid), "failed": len(rows)-len(valid), "hits": len(positions),
                "first": positions.count(1), "mentions": sum(s["mention"] for s in valid),
                "avg_position": sum(positions)/len(positions) if positions else None}


def groups(rows, key):
    out = defaultdict(list)
    for s in rows:
        out[key(s)].append(s)
    return out


def rivals(rows):
    counts = Counter()
    result = {}
    for s in rows:
        if not s["ok"] or s["mode"] == "asin":
            continue
        seen = {s["asin"]}
        for card in s["cards"]:
            asin = card["asin"]
            if asin in seen:
                continue
            seen.add(asin)
            counts[asin] += 1
            own = next((item for item in s["cards"] if item["asin"] == s["asin"]), None)
            row = result.setdefault(asin, dict(card, prompts=[], reasons=[], sample_ids=[], own_card=own))
            for k, v in (("prompts", s["prompt"]), ("reasons", card["reason"]), ("sample_ids", s["id"])):
                if v and len(row[k]) < 50 and v not in row[k]:
                    row[k].append(v)
    return [dict(result[k], count=n) for k, n in counts.most_common()]


def scene(rows):
    first = rows[0]
    change = ""
    batches = list(groups((s for s in rows if s["ok"]), lambda s: s["run_id"]).values())
    if len(batches) > 1 and first["mode"] != "asin":
        recent, previous = (any(s["position"] for s in batch) for batch in batches[:2])
        if recent != previous:
            change = "new" if recent else "lost"
    return dict(stats(rows), change=change, prompt=first["prompt"], kind=first["kind"], mode=first["mode"],
                task_id=first["task_id"], competitors=[r["asin"] for r in rivals(rows)[:5]])


def _day(row):
    return datetime.fromtimestamp(row["created"], timezone.utc).date().isoformat()


def _bound(text):
    try:
        return (date.fromisoformat(text) - date(1970, 1, 1)).days * 86400
    except ValueError:
        raise ServiceError(400, "请使用 YYYY-MM-DD 日期") from None


def _changes(db, task_id, mode):
    changes = []
    for c in db.execute("SELECT * FROM changes WHERE task_id=? ORDER BY changed DESC", (task_id,)):
        q = "SELECT s.body FROM samples s WHERE s.task_id=? AND s.version=? AND " + store.VISIBLE + " ORDER BY s.created"
        rows = [v for item in db.execute(q, (task_id, c["version"]))
                if (v := json.loads(item[0]))["mode"] == mode]
        pre = [s for s in rows if s["created"] < c["changed"]]
        post = [s for s in rows if s["created"] >= c["changed"]]
        changes.append(dict(c, pre=stats(pre), post=stats(post), mode=mode))
    return changes


def board(task_id="", mode="", kind="", start="", end="", asin="", site="", run_id="", page=1, prompt=""):
    where = [store.VISIBLE, "s.created>=?", "s.created<?"]
    args = [_bound(start) if start else 0, _bound(end)+86400 if end else 1e12]
    if args[0] >= args[1]:
        raise ServiceError(400, "起始日期不能晚于结束日期")
    for column, value in (("task_id", task_id), ("run_id", run_id)):
        if value:
            where.append("s."+column+"=?")
            args.append(value)
    for field, value in (("asin", asin.upper()), ("site", site.upper()), ("kind", kind), ("prompt", prompt)):
        if value:
            where.append("json_extract(s.body, '$."+field+"')=?")
            args.append(value)
    focus = mode or "natural"
    with store.connect() as db:
        sql = "SELECT s.body FROM samples s WHERE " + " AND ".join(where) + " ORDER BY s.created DESC,s.rowid DESC"
        rows = [json.loads(r[0]) for r in db.execute(sql, args)]
        runs = [dict(r) for r in db.execute(
            "SELECT * FROM runs WHERE task_id=? ORDER BY created DESC", (task_id,))]
        reports = [dict(r) for r in db.execute(
            "SELECT * FROM reports WHERE task_id=? ORDER BY created DESC", (task_id,))]
        changes = _changes(db, task_id, "control" if mode == "control" else "natural")
    by_mode = {k: stats(v) for k, v in groups(rows, lambda s: s["mode"]).items()}
    visible = [r for r in rows if not mode or r["mode"] == mode]
    subset = [r for r in visible if r["mode"] == focus]
    scenes = groups(visible, lambda s: (s["task_id"], s["mode"], s["kind"], s["prompt"]))
    page_size = 20
    offset = max(0, page-1)*page_size
    return {"summary": stats(subset), "by_mode": by_mode, "scenes": [scene(batch) for batch in scenes.values()],
                "trend": [dict(stats(batch), date=k) for k, batch in sorted(groups(subset, _day).items())],
                "competitors": rivals(subset), "runs": runs, "samples": visible[offset:offset+page_size],
                "total": len(visible), "page_size": page_size, "reports": reports, "changes": changes,
                "spent": sum(s["cost"] for s in visible)}
