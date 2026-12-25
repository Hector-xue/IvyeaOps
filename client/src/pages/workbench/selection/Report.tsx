/* 一份选品评估报告：结论 → 红线 → 五维评分 → AI 解读 → SOP 逐步的数据和图 → 数据声明。
   所有数字都来自后端 result（程序算好的），这里只负责摆放。 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { Button, Card, InfoTip, Meter, Notice, Pill, ProductCell, StatGroup } from "../../../components/ds";
import Icon from "../../../components/Icon";
import { MarkdownReport } from "../../../lib/reportFormat";
import { selectionDownloadUrl, type JobFull, type SelectionResult } from "../../../api/selection";
import {
  HBars, STEP_ZH, StepDots, TrendLine, VerdictPill, fmtInt, fmtMoney, fmtNum, fmtPct, fmtShort, scoreTone,
} from "./ui";

const MONTH = (m: number) => `${m} 月`;
const BASIS_TONE: Record<string, "good" | "warn" | "brand" | "neutral"> = { 实测: "good", 估算: "warn", 用户: "brand" };
const LEVEL_ZH: Record<string, { label: string; tone: "good" | "warn" | "bad" | "neutral" }> = {
  agree: { label: "一致", tone: "good" }, differ: { label: "有出入", tone: "warn" },
  diverge: { label: "差异大", tone: "bad" }, single: { label: "只有一家", tone: "neutral" }, none: { label: "都没取到", tone: "neutral" },
};

export default function Report({ job, onBack }: { job: JobFull; onBack: () => void }) {
  const r = job.result;
  if (!r) return null;
  const cur = r.input.currency;
  return (
    <div className="sel-report dsx-enter">
      <Head job={job} r={r} onBack={onBack} />
      {r.score.red_lines.length > 0 && (
        <Notice tone="bad" icon="flag">
          踩到红线：{r.score.red_lines.map((x) => `${x.label} ${x.value}（红线 ${x.threshold}）`).join("；")}
        </Notice>
      )}
      <Scorecard r={r} />
      <Card title="AI 解读" desc={r.ai.provider ? "只引用上面算好的数" : undefined}>
        {r.ai.text ? <MarkdownReport text={r.ai.text} />
          : <div className="sel-muted">这次没写成：{r.ai.error || "未知原因"}。评分、红线和下面的数据不受影响。</div>}
      </Card>
      <MarketSection r={r} cur={cur} />
      <CompetitionSection r={r} cur={cur} />
      {r.category_insight && r.category_insight.rows.length > 0 && <InsightSection r={r} />}
      <KeywordSection r={r} cur={cur} />
      <VocSection r={r} />
      <ProfitSection r={r} cur={cur} />
      <RiskSection r={r} />
      {r.cross && <CrossSection r={r} />}
      <Card title="数据声明">
        <ul className="sel-decl">
          <li>数据来自 {r.source_label}，金额为站点币种 {cur}。{r.source==="web:sellersprite" ?
            `当前页样本按父体去重。本次网页访问 ${r.spent} 次。` :
            `类目数据基于 Top100。本次约扣 ${r.spent} ${r.unit || "点"}。`}</li>
          {r.source_notes?.map((n) => <li key={n}>{r.source_label}：{n}</li>)}
          <li>「实测」是数据源原值，「估算」按写明的规则推算，「用户」是你在画像里填的。评分规则写在每一行。</li>
          {r.warnings.map((w, i) => <li key={i} className="sel-muted">取数提示：{w}</li>)}
        </ul>
      </Card>
    </div>
  );
}

function Head({ job, r, onBack }: { job: JobFull; r: SelectionResult; onBack: () => void }) {
  const total = r.score.total;
  return (
    <section className="dsx-card sel-head">
      <div className="sel-head-main">
        <button type="button" className="sel-back" onClick={onBack} aria-label="返回"><Icon name="chev-up" size={16} /></button>
        <div className="sel-head-titles">
          <div className="sel-head-kicker">{r.input.site} · {r.keywords.main || "—"} · 节点 {r.input.node_id}</div>
          <h2>{r.input.name || r.input.node_id}</h2>
          <div className="sel-head-verdict"><VerdictPill verdict={r.score.verdict} /><span>{r.score.verdict_text.replace(/^[^：]*：/, "")}</span></div>
        </div>
        <div className={"sel-total is-" + scoreTone(total)}>
          <span className="dsx-num">{total ?? "—"}</span>
          <small>总分</small>
        </div>
      </div>
      <div className="sel-head-next">
        <span className="sel-muted">这个类目值得做，下一步定规格：</span>
        <Link className="dsx-btn ghost sm" to={`/tools?spec=${encodeURIComponent(r.input.node_id)}&site=${encodeURIComponent(r.input.site)}`}
              title="去「专项分析 → 产品定义」：头部商品逐个读参数，看哪个规格段卖得好、差评集中在哪个参数">
          <Icon name="an-spec" size={14} />按规格深挖这个类目
        </Link>
      </div>
      <div className="sel-head-foot">
        <StepDots steps={job.steps} />
        <span className="sel-muted">{job.finished_at ? new Date(job.finished_at).toLocaleString("zh-CN", { hour12: false }) : ""}</span>
        <span className="sel-head-dl">
          <a className="dsx-btn ghost sm" href={selectionDownloadUrl(job.id, "html")} download title="一个文件，浏览器直接打开就是这份报告（含图表），可打印"><Icon name="download" size={14} />HTML</a>
          <a className="dsx-btn ghost sm" href={selectionDownloadUrl(job.id, "md")} download><Icon name="download" size={14} />Markdown</a>
          <a className="dsx-btn ghost sm" href={selectionDownloadUrl(job.id, "xlsx")} download><Icon name="download" size={14} />Excel</a>
          <a className="dsx-btn ghost sm" href={selectionDownloadUrl(job.id, "json")} download><Icon name="download" size={14} />JSON</a>
        </span>
      </div>
    </section>
  );
}

function Scorecard({ r }: { r: SelectionResult }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Card title="五维评分" desc="点开看每个指标和规则">
      <div className="sel-dims">
        {r.score.dims.map((d) => (
          <div key={d.key} className={"sel-dim" + (open === d.key ? " open" : "")}>
            <button type="button" className="sel-dim-row" onClick={() => setOpen(open === d.key ? null : d.key)}>
              <span className="sel-dim-name">{d.label}<small>{d.weight}%</small></span>
              <Meter value={(d.score ?? 0) / 100} tone={scoreTone(d.score)} label={d.score ?? "—"} />
              <Icon name={open === d.key ? "chev-up" : "chev-down"} size={14} />
            </button>
            {open === d.key && (
              <table className="dsx-table sel-rules">
                <tbody>
                  {d.parts.map((p) => (
                    <tr key={p.label}>
                      <td>{p.label}</td>
                      <td className="num">{p.value}</td>
                      <td className="num">{p.score == null ? "—" : Math.round(p.score)}</td>
                      <td className="sel-muted">{p.rule}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        ))}
      </div>
    </Card>
  );
}

function SectionTitle({ n, title, tip }: { n: string; title: string; tip?: string }) {
  return <span className="sel-sec-title"><b>{n}</b>{title}{tip && <InfoTip>{tip}</InfoTip>}</span>;
}

function MarketSection({ r, cur }: { r: SelectionResult; cur: string }) {
  const m = r.market;
  return (
    <Card title={<SectionTitle n="①" title="市场体检" tip="蛋糕多大、在长还是在缩" />}>
      <StatGroup cols={4} items={[
        { key: "u", label: (r.source==="web:sellersprite"?"样本父体":"Top100")+" 月销量", value: fmtInt(m.top100_units) },
        { key: "r", label: (r.source==="web:sellersprite"?"样本父体":"Top100")+" 月销售额", value: m.top100_revenue == null ? "—" : `${fmtShort(m.top100_revenue)} ${cur}` },
        { key: "y", label: "近 3 个月同比", value: fmtPct(m.category_yoy) },
        { key: "n", label: "近 6 个月新品销量占比", value: fmtPct(m.new6m.share), hint: `新品平均月销 ${fmtInt(m.new6m.avg_units)}` },
      ]} />
      {m.trend.length > 1 && (
        <div className="sel-block">
          <div className="sel-block-hd">Top100 月销量走势</div>
          <TrendLine points={m.trend.map((t) => ({ label: t.month, value: t.units }))} unit=" 件" />
        </div>
      )}
    </Card>
  );
}

function CompetitionSection({ r, cur }: { r: SelectionResult; cur: string }) {
  const c = r.competition;
  const main = c.main_band;
  return (
    <Card title={<SectionTitle n="②" title="竞争格局" tip="头部垄断多重、新品还有没有活路" />}>
      <StatGroup cols={4} items={[
        { key: "t3", label: "头部 3 品销量占比", value: fmtPct(c.top3_product_share) },
        { key: "am", label: "亚马逊自营占比", value: fmtPct(c.amazon_share) },
        { key: "lr", label: "评论 ≤300 的产品销量占比", value: fmtPct(c.low_review_share) },
        { key: "cn", label: "中国卖家销量占比", value: fmtPct(c.china_share) },
      ]} />
      <div className="sel-two">
        <div className="sel-block">
          <div className="sel-block-hd">价格带<InfoTip>{r.source==="web:sellersprite"?"样本":"Top100"}按价格等分五档。效率 = 销量占比 ÷ 商品数占比，大于 1 说明这一档单品卖得比平均好。</InfoTip></div>
          <HBars rows={c.price_bands.map((b) => ({
            key: `${b.lo}-${b.hi}`, label: `${fmtNum(b.lo)}–${fmtNum(b.hi)}`, value: b.share, text: fmtPct(b.share),
            sub: `效率 ${fmtNum(b.efficiency)}`, on: !!main && main.lo === b.lo && main.hi === b.hi,
          }))} />
          {main && <div className="sel-note">主攻价格带 {fmtNum(main.lo)}–{fmtNum(main.hi)} {cur}，FBA 费中位数 {fmtMoney(main.median_fba, cur)}</div>}
        </div>
        <div className="sel-block">
          <div className="sel-block-hd">头部品牌</div>
          <HBars rows={c.brands.slice(0, 6).map((b) => ({
            key: b.name, label: b.name || "—", value: b.share, text: fmtPct(b.share),
          }))} max={Math.max(10, ...c.brands.map((b) => b.share ?? 0))} />
        </div>
      </div>
      <div className="sel-block">
        <div className="sel-block-hd">头部竞品</div>
        <div className="dsx-table-wrap">
          <table className="dsx-table sel-prods">
            <thead><tr><th>商品</th><th className="num">价格</th><th className="num">月销</th><th className="num">评分</th>
              <th className="num">评论</th><th className="num">FBA 费</th><th className="num">上架</th></tr></thead>
            <tbody>
              {r.competitors.slice(0, 10).map((p) => (
                <tr key={p.asin}>
                  <td><ProductCell image={p.image} title={p.title} asin={p.asin} marketplace={r.input.site} sub={p.brand} to={null} size={36} /></td>
                  <td className="num">{fmtNum(p.price)}</td>
                  <td className="num">{fmtInt(p.units)}</td>
                  <td className="num">{fmtNum(p.rating, 1)}</td>
                  <td className="num">{fmtInt(p.reviews)}</td>
                  <td className="num">{fmtNum(p.fba_fee)}</td>
                  <td className="num">{p.online_date || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </Card>
  );
}

/** 整个类目洞察（附加项解锁，例：西柚「类目洞察」）。行是服务端 category_insight.view 排好的，这里只按组摆。
 *  口径是整个类目、和上面的 Top100 不同，所以单独一张卡、不进打分。 */
function InsightSection({ r }: { r: SelectionResult }) {
  const ins = r.category_insight!;
  const groups = [...new Set(ins.rows.map((x) => x.group))];
  const bands = ins.ratings.filter((b) => b.sales_share != null);
  return (
    <Card title={<SectionTitle n="②" title="整个类目洞察" tip="整个类目（不只 Top100）的集中度、新品、评分门槛和季节；口径和上面不同，不进打分" />}
          desc={`${ins.month || "最近一个完结月"} · 数据来自 ${r.source_label}`}>
      <div className="sel-ins-grid">
        {groups.map((g) => (
          <div key={g} className="sel-block sel-ins-group">
            <div className="sel-block-hd">{g}</div>
            <dl className="sel-ins-list">
              {ins.rows.filter((x) => x.group === g).map((x) => (
                <div key={x.label} className="sel-ins-row">
                  <dt>{x.label}</dt>
                  <dd><b className="dsx-num">{x.value}</b></dd>
                  {x.note && <p className="sel-muted sel-ins-note">{x.note}</p>}
                </div>
              ))}
            </dl>
          </div>
        ))}
      </div>
      {bands.length > 0 && (
        <div className="sel-block">
          <div className="sel-block-hd">按评分数分档的销量占比<InfoTip>每一档商品拿走了整个类目多少销量；右边小字是这一档的商品数占比。评论少的档位销量占比高，说明新链接也卖得动。</InfoTip></div>
          <HBars rows={bands.map((b) => ({
            key: `${b.lo}-${b.hi}`, label: b.hi == null ? `${fmtInt(b.lo)} 以上` : `${fmtInt(b.lo)}–${fmtInt(b.hi)}`,
            value: b.sales_share, text: fmtPct(b.sales_share), sub: `商品 ${fmtPct(b.count_share)}`,
          }))} />
        </div>
      )}
    </Card>
  );
}

function KeywordSection({ r, cur }: { r: SelectionResult; cur: string }) {
  const k = r.keywords;
  const season = k.season || { ratio: null, peaks: [], strong: false };
  return (
    <Card title={<SectionTitle n="③" title="需求与流量" tip="买家怎么搜、广告贵不贵、季节性多强" />}>
      <StatGroup cols={4} items={[
        { key: "sv", label: "主关键词月搜索量", value: fmtInt(k.detail?.search_volume), hint: k.main || undefined },
        { key: "cpc", label: "CPC", value: fmtMoney(k.detail?.cpc, cur) },
        { key: "fv", label: "货流值（CPC ÷ 均价）", value: fmtPct(k.flow_value), hint: "卖 100 块的货买一次点击要花多少，越低越好" },
        { key: "ss", label: "季节性峰谷比", value: season.ratio == null ? "—" : `${season.ratio.toFixed(1)} 倍`,
          hint: season.peaks.length ? "旺季 " + season.peaks.map(MONTH).join("、")
            : season.ratio == null ? (season.reason || "没判") : "无明显旺季" },
      ]} />
      {k.trend.length > 1 && (
        <div className="sel-block">
          <div className="sel-block-hd">
            搜索量走势（近 36 个月）
            {season.peaks.length > 0 && <span className="sel-muted">　浅色是旺季 {season.peaks.map(MONTH).join("、")}</span>}
          </div>
          <TrendLine points={k.trend.map((t) => ({ label: t.month, value: t.volume }))} highlight={season.peaks} />
        </div>
      )}
      {k.category_keywords.length > 0 && (
        <div className="sel-block">
          <div className="sel-block-hd">类目核心词<span className="sel-muted">　长尾词占搜索量 {fmtPct(k.long_tail_share)}</span></div>
          <div className="dsx-table-wrap">
            <table className="dsx-table">
              <thead><tr><th>关键词</th><th className="num">月搜索</th><th className="num">CPC</th><th className="num">点击转化</th><th className="num">理论 ACoS</th></tr></thead>
              <tbody>
                {k.category_keywords.slice(0, 10).map((x) => (
                  <tr key={x.keyword}>
                    <td>{x.keyword}{x.keyword_cn && <span className="sel-muted">　{x.keyword_cn}</span>}</td>
                    <td className="num">{fmtInt(x.search_volume)}</td>
                    <td className="num">{fmtNum(x.cpc)}</td>
                    <td className="num">{fmtPct(x.click_conversion)}</td>
                    <td className="num">{fmtPct(x.acos)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}

function VocSection({ r }: { r: SelectionResult }) {
  const v = r.voc;
  const max = Math.max(1, ...v.pains.map((p) => p.negative));
  return (
    <Card title={<SectionTitle n="④" title="差异化机会" tip="头部竞品的买家声音：骂得最多的就是改良方向" />}
          desc={v.asked ? `取了 ${v.asked} 个头部竞品，${v.products_covered} 个有买家声音` : undefined}>
      {v.pains.length === 0 && v.drivers.length === 0 ? <div className="sel-muted">这次没取到买家声音。</div> : (
        <div className="sel-two">
          <div className="sel-block">
            <div className="sel-block-hd">痛点（负面提及最多）</div>
            <HBars max={max} rows={v.pains.map((p) => ({
              key: p.topic, label: p.topic, value: p.negative, tone: "bad",
              text: fmtInt(p.negative), sub: `负面率 ${fmtPct(p.neg_rate, 0)}`,
            }))} />
          </div>
          <div className="sel-block">
            <div className="sel-block-hd">卖点（正面提及最多）</div>
            <HBars rows={v.drivers.map((p) => ({ key: p.topic, label: p.topic, value: p.positive, tone: "good", text: fmtInt(p.positive) }))} />
          </div>
        </div>
      )}
      {v.pains.some((p) => p.sample) && (
        <details className="sel-src">
          <summary>痛点主题的 Amazon 摘要（摘要综合正反两面，不全是差评）</summary>
          {v.pains.slice(0, 4).filter((p) => p.sample).map((p) => (
            <div key={p.topic} className="sel-quote"><b>{p.topic}</b>{p.sample}</div>
          ))}
        </details>
      )}
    </Card>
  );
}

function ProfitSection({ r, cur }: { r: SelectionResult; cur: string }) {
  const p = r.profit;
  const fx = r.sourcing.fx;
  return (
    <Card title={<SectionTitle n="⑤" title="利润测算" tip="单件利润 = 售价 − 佣金 − FBA − 采购 − 头程 − 广告 − 退货" />}
          desc="改画像里的售价、采购价、头程后重新评估，数字会跟着变">
      {p.missing.length > 0 && <Notice tone="warn">缺项：{p.missing.join("；")}</Notice>}
      <div className="sel-two">
        <div className="dsx-table-wrap">
          <table className="dsx-table sel-profit">
            <tbody>
              {p.lines.map((l) => (
                <tr key={l.key} className={l.key === "price" ? "is-price" : ""}>
                  <td>{l.label}</td>
                  <td className="num">{l.key === "price" ? "" : "−"}{fmtNum(l.value)}</td>
                  <td>{l.basis && <Pill tone={BASIS_TONE[l.basis] ?? "neutral"}>{l.basis}</Pill>}</td>
                  <td className="sel-muted">{l.note}</td>
                </tr>
              ))}
              <tr className="is-total">
                <td>单件利润</td><td className="num">{fmtNum(p.unit_profit)}</td>
                <td colSpan={2}>毛利率 <b className="dsx-num">{fmtPct(p.margin)}</b></td>
              </tr>
            </tbody>
          </table>
        </div>
        <div className="sel-block">
          <div className="sel-block-hd">三档月销（单品）</div>
          <table className="dsx-table sel-scen">
            <thead><tr><th>情景</th><th className="num">月销</th><th className="num">月利润（{cur}）</th></tr></thead>
            <tbody>
              {p.scenarios.map((s) => (
                <tr key={s.key} title={s.note}><td>{s.label}</td><td className="num">{fmtInt(s.units)}</td><td className="num">{fmtInt(s.monthly_profit)}</td></tr>
              ))}
            </tbody>
          </table>
          {p.scenarios[1]?.note && <div className="sel-note sel-muted">基准：{p.scenarios[1].note}</div>}
          <div className="sel-note">
            首批备货 {fmtNum(p.stock_months, 0)} 个月约需 <b>{fmtMoney(p.first_batch_capital, cur, 0)}</b>，
            回本约 <b>{p.payback_months == null ? "—" : `${p.payback_months} 个月`}</b>
          </div>
          {fx?.rate && <div className="sel-note sel-muted">汇率 1 {fx.currency} = {fx.rate.toFixed(4)} CNY{fx.stale ? "（旧汇率）" : ""}</div>}
          {r.sourcing.items.length > 0 && (
            <details className="sel-src">
              <summary>1688「{r.sourcing.term}」同款 {r.sourcing.items.length} 个，中位价 ¥{fmtNum(r.sourcing.median_cny)}</summary>
              <ul>
                {r.sourcing.items.slice(0, 8).map((i, n) => (
                  <li key={n}><span className="dsx-num">¥{fmtNum(i.price_cny)}</span>
                    {i.url ? <a href={i.url} target="_blank" rel="noreferrer">{i.title}</a> : i.title}
                    {i.moq != null && <span className="sel-muted">　起订 {fmtInt(i.moq)}</span>}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      </div>
    </Card>
  );
}

function RiskSection({ r }: { r: SelectionResult }) {
  const k = r.risk;
  return (
    <Card title={<SectionTitle n="⑥" title="风险排查" />}
          desc={k.patents_checked ? `相关专利 ${k.patents.length} 件，近 5 年 ${k.recent_patents ?? 0} 件；命中不等于侵权，立项前逐一比对外观和结构` : "这次没查专利"}>
      {k.patents.length > 0 && (
        <div className="dsx-table-wrap">
          <table className="dsx-table">
            <thead><tr><th>公开号</th><th>标题</th><th>申请人</th><th className="num">公开日</th></tr></thead>
            <tbody>
              {k.patents.slice(0, 10).map((p) => (
                <tr key={p.publication_no}><td className="dsx-num">{p.publication_no}</td><td>{p.title}</td>
                  <td className="sel-muted">{p.applicant}</td><td className="num">{p.publication_date}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function CrossSection({ r }: { r: SelectionResult }) {
  const x = r.cross!;
  return (
    <Card title={<SectionTitle n="⑦" title="交叉验证" tip="同一组关键词指标，各家数据源各取一遍，程序直接比对" />}>
      <div className="dsx-table-wrap">
        <table className="dsx-table">
          <thead><tr><th>指标</th>{x.sources.map((s) => <th key={s.id} className="num">{s.label}</th>)}<th>一致性</th></tr></thead>
          <tbody>
            {x.rows.filter((row) => row.level !== "none").map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                {x.sources.map((s) => <td key={s.id} className="num">{fmtShort(row.values[s.id])}</td>)}
                <td><Pill tone={LEVEL_ZH[row.level].tone}>{LEVEL_ZH[row.level].label}</Pill></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {x.sources.filter((s) => s.error).map((s) => <div key={s.id} className="sel-note sel-muted">{s.label} 没取到：{s.error}</div>)}
    </Card>
  );
}

export function StepList({ job }: { job: { steps: JobFull["steps"] } }) {
  return (
    <ol className="sel-steps">
      {job.steps.map((s) => (
        <li key={s.key} className={"is-" + s.status}>
          <i />
          <span className="sel-step-title">{s.title}</span>
          <span className="sel-step-st">{STEP_ZH[s.status]}</span>
          {s.note && <span className="sel-step-note">{s.note}</span>}
        </li>
      ))}
    </ol>
  );
}

export function ReportPlaceholder({ job, onBack, onCancel }: { job: JobFull; onBack: () => void; onCancel: () => void }) {
  const running = job.status === "queued" || job.status === "running";
  return (
    <section className="dsx-card sel-wait dsx-enter">
      <div className="sel-head-main">
        <button type="button" className="sel-back" onClick={onBack} aria-label="返回"><Icon name="chev-up" size={16} /></button>
        <div className="sel-head-titles">
          <div className="sel-head-kicker">{job.input.site} · 节点 {job.input.node_id} · 预计约 {job.estimate} {job.unit || "点"}</div>
          <h2>{job.title}</h2>
        </div>
        {running && <Button kind="ghost" icon="stop" onClick={onCancel}>停止</Button>}
      </div>
      {job.status === "failed" && <Notice tone="bad">{job.error || "失败了"}</Notice>}
      {job.status === "cancelled" && <Notice>已取消，已经发出的那次调用照常扣点，之后的没再发。</Notice>}
      <StepList job={job} />
      {running && <div className="sel-muted">后台在跑，可以切走，跑完会留在记录里。</div>}
    </section>
  );
}
