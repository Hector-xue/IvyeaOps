import { useState } from "react";
import type { ProfitResult } from "../../../api/insights";
import { fmtMoney } from "../../../components/insights/ui";
import { Card, Segmented } from "../../../components/ds";
import "./profit-chart.css";

type View = "store" | "asin";
type Point = { label: string; profit: number };

// 结算数据只有时段合计。直接比较报表毛利，避免按日期平摊或把缺失的费用当成零。
export default function ProfitChart({stores, rows}: Pick<ProfitResult, "stores" | "rows">) {
  const [view, setView] = useState<View>();
  const byItem = rows.length > 0 && (view ?? (stores.length === 1 ? "asin" : "store")) === "asin";
  const groups = new Map<string,Point[]>();
  let unknown = 0;
  for (const row of byItem ? rows : stores) {
    if (!row.currency || row.profit == null || !Number.isFinite(row.profit)) {
      unknown++;
      continue;
    }
    const label = "asin" in row ? row.asin + (stores.length > 1 ? " · " + row.store : "") : row.store;
    const group = groups.get(row.currency) ?? [];
    group.push({label,profit:row.profit});
    groups.set(row.currency, group);
  }
  if (!stores.length) return null;
  return <div className="pf-chart">
    <Card title="毛利对比" actions={rows.length > 0 &&
      <Segmented<View> size="sm" value={byItem ? "asin" : "store"} onChange={setView}
        options={[{value:"store",label:"按店铺"},{value:"asin",label:"按 ASIN"}]}/>}>
      <div className="pf-key">
        <span>盈利</span><span>亏损</span>
        {groups.size > 1 && <small>各币种独立刻度</small>}
        {unknown > 0 && <small>{unknown} 项毛利或币种待核对</small>}
      </div>
      <div className="pf-panels">
        {[...groups].map(([currency,points]) => {
          points.sort((a,b) => Math.abs(b.profit) - Math.abs(a.profit));
          const max = Math.abs(points[0].profit);
          return <section key={currency} aria-label={currency+" 毛利"}>
            <div className="pf-scale"><strong>{currency}</strong>
              {points.length>6 && <small>按盈亏绝对值取前 6 项</small>}</div>
            {points.slice(0,6).map(({label,profit},index) => {
              const width = max ? Math.abs(profit) / max * 50 : 0;
              return <div className="pf-line" key={index} data-sign={Math.sign(profit)}>
                <span>{label}</span><b>{fmtMoney(profit,currency)}</b>
                <div aria-hidden="true"><i style={{left:(profit < 0 ? 50 - width : 50)+"%",width:width+"%"}}/></div>
              </div>;
            })}
          </section>;
        })}
      </div>
    </Card>
  </div>;
}
