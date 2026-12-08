import { Button } from "../../components/ds";
import { useState } from "react";
import DeepHistory from "./deep-analysis/DeepHistory";
import Icon from "../../components/Icon";
import DeepTool from "./insight/DeepTool";

// 五个工具都是同一个外壳（DeepTool）：填参数 → 后台任务 → 报告，数字由程序从 Sorftime 算出
const KeywordCompetition = () => <DeepTool kind="deep_keyword" />;
const CompetitorLookup = () => <DeepTool kind="deep_competitor" />;
const TrafficDiagnosis = () => <DeepTool kind="deep_traffic" />;
const ReviewClustering = () => <DeepTool kind="deep_reviews" />;
const ListingRewrite = () => <DeepTool kind="deep_listing" />;

const TOOLS = [
  { key: "keyword", icon: "search", tone: "var(--viz-traffic)", title: "关键词竞争分析", desc: "首页被谁占着、新品还有没有位置、长尾词", component: KeywordCompetition },
  { key: "competitor", icon: "market", tone: "var(--viz-ads)", title: "竞品反查", desc: "竞品的流量词：哪些自然位强、哪些靠广告撑", component: CompetitorLookup },
  { key: "traffic", icon: "ad-waste", tone: "var(--viz-refund)", title: "流量异动诊断", desc: "按天对比销量 / 价格 / 排名，逐条排查掉量原因", component: TrafficDiagnosis },
  { key: "reviews", icon: "assistant", tone: "var(--viz-sales)", title: "评论聚类", desc: "差评主题占比（程序计数）和改法", component: ReviewClustering },
  { key: "listing", icon: "listing", tone: "var(--viz-traffic)", title: "Listing 批量改写", desc: "多 ASIN 标题 / 五点 / 描述改写，程序校验关键词覆盖", component: ListingRewrite },
  { key: "history", icon: "history", tone: "var(--ds-series-prev)", title: "分析历史", desc: "这几个工具和任务台生成的报告都在这里", component: DeepHistory },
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
