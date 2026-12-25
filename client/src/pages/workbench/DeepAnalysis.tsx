import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import DeepHistory from "./deep-analysis/DeepHistory";
import Icon from "../../components/Icon";
import DeepTool, { type DeepKind } from "./insight/DeepTool";

/* 专项分析：六个工具 + 分析历史。产品定义常驻整行在最上（2026-12-17），其余两列三行，每张卡片里直接填参数、看最近的报告（2026-12-15）。
   以前是一行四张小卡片，点开才能用、用完还要点「返回工具列表」，不如上面三个大卡片顺手（维护者原话）。
   打开一份报告时那张卡片撑满整行（报告表格窄了没法看），关掉回到两列。
   六个工具共用 DeepTool：数字由程序从所选数据源算出（server/app/services/insight/deep.py、insight/spec/）。 */

/** wide：常驻整行（表单字段多，放半宽挤成两三行）。整行一张 + 其余两两成对，网格不会剩单张。 */
type Tool = { key: string; icon: string; title: string; desc: string; kind?: DeepKind; wide?: boolean };

const TOOLS: Tool[] = [
  { key: "spec", icon: "an-spec", title: "产品定义（规格级选品）", wide: true, kind: "deep_spec",
    desc: "类目头部商品逐个读参数：哪个规格段卖得好、商品还少，差评集中在哪个参数，外观怎么走，出一份带依据的产品定义书" },
  { key: "keyword", icon: "an-keyword", title: "关键词竞争分析", desc: "首页被谁占着、新品还有没有位置、长尾词", kind: "deep_keyword" },
  { key: "competitor", icon: "an-competitor", title: "竞品反查", desc: "竞品的流量词：哪些自然位强、哪些靠广告撑", kind: "deep_competitor" },
  { key: "traffic", icon: "an-traffic", title: "流量异动诊断", desc: "按天对比销量（或流量）、价格、排名，逐条排查掉量原因", kind: "deep_traffic" },
  { key: "reviews", icon: "an-reviews", title: "评论聚类", desc: "单品、几个 ASIN 对比或整个类目：差评主题占比（程序计数）和改法", kind: "deep_reviews" },
  { key: "listing", icon: "an-rewrite", title: "Listing 批量改写", desc: "多 ASIN 标题 / 五点 / 描述改写，程序校验关键词覆盖", kind: "deep_listing" },
  { key: "history", icon: "an-history", title: "分析历史", desc: "这几个工具和任务台生成的报告都在这里" },
];

/** 别处跳过来时预填的参数（选品报告「按规格深挖这个类目」→ /tools?spec=<nodeId>&site=US）。 */
export type ToolPreset = { query: string; site?: string; report?: string };

function ToolCard({ tool, preset }: { tool: Tool; preset?: ToolPreset }) {
  const [wide, setWide] = useState(false);
  const ref = useRef<HTMLElement>(null);
  const onOpen = useCallback((open: boolean) => setWide(open), []);
  // 撑满整行后报告从卡片顶上开始：卡片顶不在视口里就滚过去（关掉时不动，免得跳）
  useEffect(() => {
    const el = ref.current;
    if (wide && el && el.getBoundingClientRect().top < 0) el.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [wide]);
  // 带着预填参数跳过来：滚到这张卡
  useEffect(() => {
    if (preset) ref.current?.scrollIntoView({ block: "start", behavior: "smooth" });
  }, [preset]);
  return (
    <section ref={ref} className={"dsx-card tlx-card tlx-mini" + (wide || tool.wide ? " is-wide" : "")} data-tool={tool.key}>
      <div className="tlx-hd">
        <span className="tlx-ic"><Icon name={tool.icon} size={19} /></span>
        <div className="tlx-titles">
          <h2>{tool.title}</h2>
          <p>{tool.desc}</p>
        </div>
      </div>
      {tool.kind ? <DeepTool kind={tool.kind} onOpen={onOpen} preset={preset} /> : <DeepHistory onOpen={onOpen} />}
    </section>
  );
}

/** URL 参数 → 哪张卡预填什么。只认登记过的键，其余忽略。 */
const PRESET_KEYS: Record<string, string> = { spec: "spec" };

export default function DeepAnalysis() {
  const [search] = useSearchParams();
  const [presets, setPresets] = useState<Record<string, ToolPreset>>({});
  useEffect(() => {
    const next: Record<string, ToolPreset> = {};
    for (const [param, toolKey] of Object.entries(PRESET_KEYS)) {
      const q = search.get(param);
      if (q) next[toolKey] = { query: q, site: search.get("site") || undefined };
    }
    const report = search.get("specReport");
    if (report && /^[a-f0-9]{12}$/.test(report)) next.spec = { query:"", report };
    setPresets(next);
  }, [search]);
  return (
    <section className="tlx-deep">
      <div className="capx-section-hd">
        <div>
          <h2>专项分析</h2>
          <p>针对一个问题深挖：产品定义、关键词、竞品、流量异动、评论和批量改写</p>
        </div>
      </div>
      <div className="tlx-pair">
        {TOOLS.map((t) => <ToolCard key={t.key} tool={t} preset={presets[t.key]} />)}
      </div>
    </section>
  );
}
