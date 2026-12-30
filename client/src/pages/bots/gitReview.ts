import type { LineComment } from "../../api/bots";

export type DiffLine = {
  kind: "add" | "del" | "ctx" | "hunk"; text: string; hunk: number; oldNo: number | null; newNo: number | null;
};
export type ReviewNote = LineComment & { side: "old" | "new"; excerpt: string };
export type Pending = ReviewNote & { limit: number; editing?: number };

// The numstat and unified diff are generated for the same range in the same order.
// Use numstat paths for Git-quoted names and renames. Never invent lines for diff metadata.
export function parseDiff(diff: string, paths: string[] = []): Record<string, DiffLine[]> {
  const out: Record<string, DiffLine[]> = Object.create(null);
  let rows: DiffLine[] | undefined, file = -1, hunk = 0, oldNo = 0, newNo = 0;
  for (const raw of diff.split("\n")) {
    if (raw.startsWith("diff --git ")) {
      const path = paths[++file] ?? raw.split(" b/").pop()!;
      rows = out[path] = [];
      hunk = 0;
      continue;
    }
    if (!rows) continue;
    const match = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(raw);
    if (match) {
      oldNo = Number(match[1]);
      newNo = Number(match[2]);
      rows.push({ kind: "hunk", text: raw, hunk: ++hunk, newNo: null, oldNo: null });
    } else if (hunk && /^[-+ ]/.test(raw)) {
      const kind = raw[0] === "+" ? "add" : raw[0] === "-" ? "del" : "ctx";
      rows.push({ kind, text: raw.slice(1), hunk, oldNo: kind === "add" ? null : oldNo++,
        newNo: kind === "del" ? null : newNo++ });
    }
  }
  return out;
}

export function draftAt(file: string, rows: DiffLine[], row: DiffLine, editing?: number): Pending {
  const side = row.kind === "del" ? "old" : "new";
  const line = (side === "old" ? row.oldNo : row.newNo)!;
  const limit = rows.reduce((n, r) => r.hunk === row.hunk ? (side === "old" ? r.oldNo : r.newNo) ?? n : n, line);
  return { file, line, start_line: line, side, text: "", excerpt: "", limit, editing };
}

export function rangeLabel(note: LineComment) {
  const start = note.start_line ?? note.line;
  return (note.side === "old" ? "旧版" : "新版") + "第 " + start + (start === note.line ? "" : "–" + note.line) + " 行";
}

export function makeNote(draft: Pending, rows: DiffLine[]): ReviewNote {
  const { file, line, start_line, side, text } = draft;
  const range = rows.filter(r => {
    const n = side === "old" ? r.oldNo : r.newNo;
    return n !== null && n >= (start_line ?? line) && n <= line;
  });
  const excerpt = range.slice(0, 5).map(r => {
    const n = side === "old" ? r.oldNo : r.newNo;
    return n + " " + (r.text.length > 160 ? r.text.slice(0, 160) + "…" : r.text);
  }).join("\n") + (range.length > 5 ? "\n…" : "");
  return { file, line, start_line, side, text: text.trim(), excerpt };
}

export function reviewSource(commit: string, notes: ReviewNote[]) {
  return ["提交 " + commit, ...notes.map(n =>
    n.file + " · " + rangeLabel(n) + "\n代码摘录\n" + n.excerpt + "\n审阅意见\n" + n.text)].join("\n\n");
}
