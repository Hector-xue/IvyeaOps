/* 报告表格「页面上看的那一份」：去掉 hide 列（只进 Excel / Markdown 的明细），num / nowrap 列号跟着挪。
   和后端 doc._visible 同一个口径（HTML 下载也是这样收的）。纯函数，不碰 DOM。 */
import type { Block } from "../../../api/insight";

export type TableBlock = Extract<Block, { t: "table" }>;

export function visibleTable(b: TableBlock): TableBlock {
  const hide = new Set(b.hide || []);
  if (hide.size === 0) return b;
  const keep = b.head.map((_, i) => i).filter((i) => !hide.has(i));
  const pos = new Map(keep.map((old, i) => [old, i] as const));
  const remap = (cols: number[]) => cols.filter((i) => pos.has(i)).map((i) => pos.get(i) as number);
  return {
    ...b,
    head: keep.map((i) => b.head[i]),
    rows: b.rows.map((r) => keep.filter((i) => i < r.length).map((i) => r[i])),
    num: remap(b.num),
    nowrap: remap(b.nowrap),
    hide: [],
  };
}
