/* 2~3 份选品报告并排：总分、五维、红线和关键指标一屏看完，每行标出最好的那一格。 */
import { useEffect, useState } from "react";
import Icon from "../../../components/Icon";
import { Notice, Skeleton } from "../../../components/ds";
import { errText } from "../../../lib/errText";
import { selectionJob, type JobFull, type SelectionResult } from "../../../api/selection";
import { VerdictPill, fmtInt, fmtMoney, fmtNum, fmtPct, scoreTone } from "./ui";

type Row = { label: string; get: (r: SelectionResult) => number | null | undefined; fmt: (v: number | null | undefined, r: SelectionResult) => string; better?: "high" | "low" };

const ROWS: { group: string; rows: Row[] }[] = [
  { group: "市场", rows: [
    { label: "Top100 月销量", get: (r) => r.market.top100_units, fmt: fmtInt, better: "high" },
    { label: "近 3 个月同比", get: (r) => r.market.category_yoy, fmt: (v) => fmtPct(v), better: "high" },
    { label: "近 6 个月新品销量占比", get: (r) => r.market.new6m.share, fmt: (v) => fmtPct(v), better: "high" },
  ] },
  { group: "竞争", rows: [
    { label: "头部 3 品销量占比", get: (r) => r.competition.top3_product_share, fmt: (v) => fmtPct(v), better: "low" },
    { label: "亚马逊自营占比", get: (r) => r.competition.amazon_share, fmt: (v) => fmtPct(v), better: "low" },
    { label: "评论 ≤300 的产品销量占比", get: (r) => r.competition.low_review_share, fmt: (v) => fmtPct(v), better: "high" },
  ] },
  { group: "需求", rows: [
    { label: "主关键词月搜索量", get: (r) => r.keywords.detail?.search_volume, fmt: fmtInt, better: "high" },
    { label: "货流值（CPC ÷ 均价）", get: (r) => r.keywords.flow_value, fmt: (v) => fmtPct(v), better: "low" },
    { label: "季节性峰谷比", get: (r) => r.keywords.season?.ratio, fmt: (v) => (v == null ? "—" : `${v.toFixed(1)} 倍`), better: "low" },
  ] },
  { group: "利润", rows: [
    { label: "售价", get: (r) => r.profit.price, fmt: (v, r) => fmtMoney(v, r.input.currency) },
    { label: "单件利润", get: (r) => r.profit.unit_profit, fmt: (v, r) => fmtMoney(v, r.input.currency) },
    { label: "毛利率", get: (r) => r.profit.margin, fmt: (v) => fmtPct(v), better: "high" },
    { label: "回本月数", get: (r) => r.profit.payback_months, fmt: (v) => (v == null ? "—" : `${v} 个月`), better: "low" },
  ] },
  { group: "风险", rows: [
    { label: "退货率", get: (r) => r.market.return_rate, fmt: (v) => fmtPct(v), better: "low" },
    { label: "近 5 年相关专利", get: (r) => r.risk.recent_patents, fmt: (v) => (v == null ? "没查" : String(v)), better: "low" },
  ] },
];

export default function Compare({ ids, onBack, onOpen }: { ids: string[]; onBack: () => void; onOpen: (id: string) => void }) {
  const [jobs, setJobs] = useState<JobFull[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    Promise.all(ids.map(selectionJob)).then(setJobs).catch((e) => setErr(errText(e, "报告没取到")));
  }, [ids]);

  const ok = (jobs ?? []).filter((j) => j.result);
  // 金额只在同一币种时才比大小（跨站点的售价、利润不可比）
  const sameCur = new Set(ok.map((j) => j.result!.input.currency)).size <= 1;
  const best = (row: Row): number | null => {
    if (!row.better) return null;
    const vals = ok.map((j) => row.get(j.result!)).filter((v): v is number => v != null);
    if (vals.length < 2 || vals.every((v) => v === vals[0])) return null;   // 全一样就没有「更好」
    return row.better === "high" ? Math.max(...vals) : Math.min(...vals);
  };
  const dimKeys = ok[0]?.result?.score.dims.map((d) => ({ key: d.key, label: d.label, weight: d.weight })) ?? [];

  return (
    <section className="dsx-card tlx-card sel-cmp dsx-enter">
      <div className="sel-head-main">
        <button type="button" className="sel-back" onClick={onBack} aria-label="返回"><Icon name="chev-up" size={16} /></button>
        <div className="sel-head-titles"><h2>对比 {ids.length} 个细分市场</h2>
          {!sameCur && <div className="sel-muted">站点币种不同，金额只并列不比大小</div>}</div>
      </div>
      {err && <Notice tone="bad">{err}</Notice>}
      {!jobs && !err && <Skeleton rows={6} />}
      {ok.length > 0 && (
        <div className="dsx-table-wrap">
          <table className="dsx-table sel-cmp-tbl">
            <thead>
              <tr>
                <th />
                {ok.map((j) => (
                  <th key={j.id}>
                    <button type="button" className="sel-cmp-name" onClick={() => onOpen(j.id)}>{j.result!.input.name || j.input.node_id}</button>
                    <div className="sel-muted">{j.input.site} · {j.result!.keywords.main || "—"}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr className="is-total">
                <td>总分 / 结论</td>
                {ok.map((j) => (
                  <td key={j.id}><span className={"sel-score is-" + scoreTone(j.result!.score.total)}>{j.result!.score.total ?? "—"}</span>{" "}
                    <VerdictPill verdict={j.result!.score.verdict} /></td>
                ))}
              </tr>
              <tr>
                <td>红线</td>
                {ok.map((j) => (
                  <td key={j.id} className={j.result!.score.red_lines.length ? "sel-bad" : "sel-muted"}>
                    {j.result!.score.red_lines.length ? j.result!.score.red_lines.map((x) => x.label).join("、") : "无"}
                  </td>
                ))}
              </tr>
              <tr className="sel-cmp-group"><td colSpan={ok.length + 1}>五维评分</td></tr>
              {dimKeys.map((d) => {
                const vals = ok.map((j) => j.result!.score.dims.find((x) => x.key === d.key)?.score ?? null);
                const nums = vals.filter((v): v is number => v != null);
                const top = nums.length >= 2 && !nums.every((v) => v === nums[0]) ? Math.max(...nums) : null;
                return (
                  <tr key={d.key}>
                    <td>{d.label}<span className="sel-muted"> {d.weight}%</span></td>
                    {vals.map((v, i) => <td key={ok[i].id} className={"num" + (top != null && v === top ? " is-best" : "")}>{v ?? "—"}</td>)}
                  </tr>
                );
              })}
              {ROWS.map((g) => (
                <FragmentRows key={g.group} group={g.group} rows={g.rows} jobs={ok} best={best} sameCur={sameCur} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function FragmentRows({ group, rows, jobs, best, sameCur }: {
  group: string; rows: Row[]; jobs: JobFull[]; best: (r: Row) => number | null; sameCur: boolean;
}) {
  return (
    <>
      <tr className="sel-cmp-group"><td colSpan={jobs.length + 1}>{group}</td></tr>
      {rows.map((row) => {
        const sample = row.label==="Top100 月销量" && jobs.some(j=>j.source==="web:sellersprite");
        const b = !sample && row.better && (sameCur || group !== "利润") ? best(row) : null;
        return (
          <tr key={row.label}>
            <td>{sample?"各自样本月销量":row.label}</td>
            {jobs.map((j) => {
              const v = row.get(j.result!);
              return <td key={j.id} className={"num" + (b != null && v === b ? " is-best" : "")}>{row.fmt(v, j.result!)}</td>;
            })}
          </tr>
        );
      })}
    </>
  );
}
