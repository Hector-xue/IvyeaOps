import ChipMenu from "./ChipMenu";

const labels: Record<string, string> = {
  "": "默认", default: "默认", adaptive: "自动", none: "关闭", minimal: "极低",
  low: "低", medium: "中", high: "高", xhigh: "超高", max: "最高", ultra: "极限", persistent: "持续",
};
export const effortLabel = (level: string) => labels[level] ?? level;
const botLevels = ["low", "medium", "high", "xhigh", "max"];

export default function EffortPicker({value, onChange, levels, defaultEffort, inherit}: {
  value: string; onChange: (v: string) => void; levels?: string[]; defaultEffort?: string; inherit?: string;
}) {
  const bot = !levels;
  const current = defaultEffort ? "（" + effortLabel(defaultEffort) + " · " + defaultEffort + "）" : "";
  const label = !value && inherit ? "跟随工作单" : effortLabel(value);
  if (levels && !levels.length) {
    return <span className="cc-chip cc-effort is-fixed" title="当前模型未提供可调推理档位，可切换模型后再选">推理默认</span>;
  }
  return <ChipMenu className={"cc-effort" + (value && value !== "default" ? " is-picked" : "")}
    icon="brain" label={"推理 · " + label} value={value} onChange={onChange} width={312}
    title={bot ? "Bot 推理档位" : "推理档位"}
    options={[
      ...(inherit ? [{value:"", label:"跟随工作单", sub:"当前为" + effortLabel(inherit)}] : []),
      {value:"adaptive", label:"自动", sub: bot ? "按任务卡难度选档，可用时匹配同一引擎的模型" : "按本轮任务难度选低、中或高档"},
      {value:bot ? "default" : "", label:"跟随默认" + current, sub:bot ? "手选档位不可用时，优先用相邻档，再回到默认" : "保留智能体自己的配置"},
      ...(levels ?? botLevels).map(v => ({value:v, label:effortLabel(v) + " · " + v})),
    ]} />;
}
