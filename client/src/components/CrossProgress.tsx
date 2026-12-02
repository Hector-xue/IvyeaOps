/** 生成过程中，交叉验证那几家各自取到没有。进度条下面一行。 */
import Icon from "./Icon";

export type CrossState = {
  sources: string[];
  done: Record<string, { ok: boolean; error?: string | null }>;
  counts?: { agree: number; differ: number; diverge: number };
  compared?: number;
};

type CrossEvt =
  | { type: "crosscheck"; phase: "start"; sources: string[] }
  | { type: "crosscheck"; phase: "source"; source: string; ok: boolean; error?: string | null }
  | { type: "crosscheck"; phase: "done"; counts: { agree: number; differ: number; diverge: number }; compared: number };

export function crossReducer(state: CrossState | null, evt: CrossEvt): CrossState {
  const s = state || { sources: [], done: {} };
  if (evt.phase === "start") return { ...s, sources: evt.sources };
  if (evt.phase === "source") return { ...s, done: { ...s.done, [evt.source]: { ok: evt.ok, error: evt.error } } };
  return { ...s, counts: evt.counts, compared: evt.compared };
}

export default function CrossProgress({ state }: { state: CrossState }) {
  const c = state.counts;
  return (
    <div className="xc-prog">
      <span className="xc-prog-t">交叉验证</span>
      {state.sources.map((label) => {
        const d = state.done[label];
        return (
          <span key={label} className={"xc-prog-s " + (!d ? "wait" : d.ok ? "ok" : "bad")} title={d?.error || undefined}>
            {d ? <Icon name={d.ok ? "step-ok" : "step-err"} size={13} /> : <i className="xc-spin" />}
            {label}{d && !d.ok ? " 没取到" : ""}
          </span>
        );
      })}
      {c && (state.compared ?? 0) > 0 && (
        <span className="xc-prog-sum">
          {c.agree} 项一致{c.differ ? ` · ${c.differ} 项有出入` : ""}{c.diverge ? <b> · {c.diverge} 项差异大</b> : ""}
        </span>
      )}
    </div>
  );
}
