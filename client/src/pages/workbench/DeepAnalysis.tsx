import { Button } from "../../components/ds";
import { useState } from "react";
import KeywordCompetition from "./deep-analysis/KeywordCompetition";
import CompetitorLookup from "./deep-analysis/CompetitorLookup";
import TrafficDiagnosis from "./deep-analysis/TrafficDiagnosis";
import ReviewClustering from "./deep-analysis/ReviewClustering";
import ListingRewrite from "./deep-analysis/ListingRewrite";
import DeepHistory from "./deep-analysis/DeepHistory";
import Icon from "../../components/Icon";

const TOOLS = [
  { key: "keyword", icon: "search", tone: "var(--viz-traffic)", title: "关键词竞争分析", desc: "反查 ABA/搜索量与头部 ASIN 份额", component: KeywordCompetition },
  { key: "competitor", icon: "market", tone: "var(--viz-ads)", title: "竞品反查", desc: "竞品 ASIN 的流量词 / 排名 / 广告结构", component: CompetitorLookup },
  { key: "traffic", icon: "ad-waste", tone: "var(--viz-refund)", title: "流量异动诊断", desc: "自有 ASIN 流量下跌根因分析", component: TrafficDiagnosis },
  { key: "reviews", icon: "assistant", tone: "var(--viz-sales)", title: "评论聚类", desc: "差评差异化成因识别与修复建议", component: ReviewClustering },
  { key: "listing", icon: "listing", tone: "var(--viz-traffic)", title: "Listing 批量改写", desc: "多 ASIN 标题 / 五点 / QA 批量生成", component: ListingRewrite },
  { key: "history", icon: "history", tone: "var(--ds-series-prev)", title: "分析历史", desc: "IvyeaAgent 生成的分析报告都保存在这里", component: DeepHistory },
] as const;

type ToolKey = (typeof TOOLS)[number]["key"];

export default function DeepAnalysis() {
  const [active, setActive] = useState<ToolKey | null>(null);
  const activeTool = TOOLS.find((t) => t.key === active);

  return (
    <section className="tlx-deep">
      <div className="capx-section-hd">
        <div>
          <h2>{activeTool ? activeTool.title : "专项分析"}</h2>
          <p>{activeTool ? activeTool.desc : "针对一个问题深挖：关键词、竞品、流量异动、评论和批量改写"}</p>
        </div>
        {activeTool && <Button kind="ghost" onClick={() => setActive(null)}>← 返回工具列表</Button>}
      </div>

      {!active || !activeTool ? (
        <div className="tlx-grid">
          {TOOLS.map((t) => (
            <button key={t.key} className="dsx-card tlx-tool" onClick={() => setActive(t.key)}>
              <i className="da-ic tlx-tool-ic tone-ic" style={t.tone ? { ["--tone" as string]: t.tone } : undefined}><Icon name={t.icon} size={17} /></i>
              <span className="tlx-tool-title">{t.title}</span>
              <span className="tlx-tool-desc">{t.desc}</span>
              <span className="tlx-tool-go">打开<Icon name="arrow-right" size={14} /></span>
            </button>
          ))}
        </div>
      ) : (
        <div className="dsx-enter">
          <activeTool.component />
        </div>
      )}
    </section>
  );
}
