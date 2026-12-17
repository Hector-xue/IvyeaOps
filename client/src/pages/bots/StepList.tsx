/**
 * 一张卡的步骤清单：「✓ 读取 src/todos.mjs」「✓ 编辑 src/reminders.mjs  +46 −3」「◌ 运行 pnpm test  8 passed」。
 * 换号单独画成一张小卡（「已换到 个人账号 接着做」）—— 只有这句话，没有额度数，不编。
 *
 * 步骤多时默认只露最后几步，点「前面还有 N 步」展开；跑着的卡永远看得到正在跑的那一步。
 */
import { useState } from "react";
import Icon from "../../components/Icon";
import type { TraceStep } from "../../api/bots";

const VERB_ICON: Record<string, string> = {
  read: "tool-read", edit: "edit", write: "tool-write", run: "tool-shell", search: "tool-grep",
  web: "tool-fetch", plan: "step-plan", data: "step-mcp", tool: "step-tool", account: "swap",
};
/** 每类动作一个色位：读是蓝、改 / 写是橙、跑命令是紫、搜和上网是青、取数是绿（真颜色在 CSS 里由数据色令牌调） */
const VERB_TONE: Record<string, string> = {
  read: "blue", edit: "orange", write: "orange", run: "violet", search: "teal", web: "teal",
  plan: "blue", data: "green", tool: "green", account: "rose",
};

function Glyph({ s, live }: { s: TraceStep; live: boolean }) {
  if (s.status === "error") return <span className="bw-step-g bad"><Icon name="x" size={11} strokeWidth={2.2} /></span>;
  if (s.status === "run" && live) return <span className="bw-step-g run"><span className="bw-spin" /></span>;
  return <span className="bw-step-g ok"><Icon name="check" size={11} strokeWidth={2.2} /></span>;
}

export default function StepList({ steps, live = false, keep = 6, label }: {
  steps: TraceStep[]; live?: boolean; keep?: number; label?: (id: string) => string;
}) {
  const [all, setAll] = useState(false);
  if (!steps.length) return null;
  const hidden = all ? 0 : Math.max(0, steps.length - keep);
  const shown = steps.slice(hidden);
  return (
    <ol className="bw-steps">
      {hidden > 0 && (
        <li className="bw-steps-more">
          <button type="button" onClick={() => setAll(true)}>前面还有 {hidden} 步</button>
        </li>
      )}
      {shown.map((s, i) => (s.verb === "account" ? (
        <li key={hidden + i} className="bw-step account">
          <Icon name="swap" size={13} /><span>{s.target}</span>
        </li>
      ) : (
        <li key={hidden + i} className={"bw-step st-" + s.status}>
          <Glyph s={s} live={live} />
          <span className={"bw-step-ic t-" + (VERB_TONE[s.verb] || "green")}><Icon name={VERB_ICON[s.verb] || "step-tool"} size={12} /></span>
          <span className="bw-step-verb">{s.label}</span>
          <code className="bw-step-target" title={s.target}>{s.target}</code>
          {(s.add > 0 || s.del > 0) && (
            <span className="bw-step-delta">{s.add > 0 && <i className="add">+{s.add}</i>}{s.del > 0 && <i className="del">−{s.del}</i>}</span>
          )}
          {s.by && label && <span className="bw-step-by">{label(s.by)}</span>}
          {s.note && <span className={"bw-step-note" + (s.status === "error" ? " bad" : "")}>{s.note}</span>}
        </li>
      )))}
    </ol>
  );
}
