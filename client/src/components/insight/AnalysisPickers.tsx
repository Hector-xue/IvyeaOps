/**
 * 报告类页面的「数据源 / 补充词源 / 谁来分析」三个选择器（关键词策略先用，其它报告页可直接复用）。
 *
 * 选项全从后端 GET /insight/options 来：没就绪的照样列出来、灰掉、写明缺什么 ——
 * 不让用户以为「没有这个选项」，也不让他选了一个跑起来才报错的。
 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useSpriteHistoryOption } from "../../lib/spriteHistory";
import { MultiSelect, Select } from "../ds";
import { insightKinds, insightOptions, type InsightChoice, type InsightKind, type InsightOptions } from "../../api/insight";

export function useInsightOptions(): InsightOptions | null {
  const [opts, setOpts] = useState<InsightOptions | null>(null);
  useEffect(() => {
    let alive = true;
    insightOptions().then((o) => { if (alive) setOpts(o); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  return opts;
}

/** 一种报告的定义（含它能选的数据源）；接口不通时返回 null。 */
export function useInsightKind(key: string): InsightKind | null {
  const [kind, setKind] = useState<InsightKind | null>(null);
  useEffect(() => {
    let alive = true;
    insightKinds().then((r) => { if (alive) setKind(r.kinds.find((k) => k.key === key) || null); }).catch(() => undefined);
    return () => { alive = false; };
  }, [key]);
  return kind;
}

/** 主数据源（一份报告的指标从哪来）。list 给了就用它（某一种报告自己能用的那几家，见 /insight/kinds）。 */
export function SourcePicker({ opts, value, onChange, list: own, disabled }: {
  opts: InsightOptions | null; value: string; onChange: (id: string) => void; list?: InsightChoice[]; disabled?: boolean;
}) {
  const list = own || opts?.sources || [{ id: "sorftime", label: "Sorftime", ready: true, note: "" }];
  const navigate = useNavigate();
  const history = useSpriteHistoryOption();
  const options = list.filter(s => !history || s.id !== "web:sellersprite")
    .map(s => ({ value: s.id, label: s.label, disabled: !s.ready, sub: s.ready ? s.sub : s.note }));
  const shown = history && value === "web:sellersprite" ? history.label : list.find(s => s.id === value)?.label || value;
  return (
    <Select<string> icon="report" disabled={disabled} value={value}
      onChange={id => history && id === history.value ? navigate(history.value) : onChange(id)}
      label={<><span className="dsx-picker-cap">数据源</span>{shown}</>}
      options={history ? [...options, history] : options} />
  );
}

/** 谁来读产品、判词、写说明。"" = 跟随「系统配置 → 智能体」里的全局智能体。 */
export function AgentPicker({ opts, value, onChange }: {
  opts: InsightOptions | null; value: string; onChange: (id: string) => void;
}) {
  const agents = opts?.agents || [];
  const current = agents.find((a) => a.current);
  const options = [
    { value: "", label: "跟随全局", sub: current ? current.label : undefined },
    ...agents.map((a) => ({ value: a.id, label: a.label, disabled: !a.ready, sub: a.ready ? undefined : a.note })),
  ];
  const shown = value ? (agents.find((a) => a.id === value)?.label || value) : `跟随全局${current ? `（${current.label}）` : ""}`;
  return (
    <Select<string> icon="model" value={value} onChange={onChange}
      label={<><span className="dsx-picker-cap">AI 分析</span>{shown}</>} options={options} />
  );
}

/** 补充词源（多选；空 = 全部已配好的）。没配好的写在下面，告诉用户去哪配。 */
export function ExtraSourcePicker({ opts, value, onChange }: {
  opts: InsightOptions | null; value: string[]; onChange: (ids: string[]) => void;
}) {
  const all = opts?.extra_sources || [];
  const ready = all.filter((s) => s.ready);
  const missing = all.filter((s) => !s.ready);
  return (
    <>
      {ready.length > 0
        ? <MultiSelect<string> icon="report" value={value} onChange={onChange} allLabel="全部已配好的" unit="个来源"
            options={ready.map((s) => ({ value: s.id, label: s.label }))} />
        : <span className="kws-muted">还没有配好的补充词源</span>}
      {missing.length > 0 && (
        <i className="kws-src-miss">{missing.map((s) => `${s.label}：${s.note}`).join("；")}</i>
      )}
    </>
  );
}
