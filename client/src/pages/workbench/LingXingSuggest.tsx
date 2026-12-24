// 优化建议 = 规则引擎（确定性候选）+ AI 分析（LLM 建议）两个子视图。
// 两边都支持勾选多条 → 批量生成工单（后台复核）→ 一键跳到「工单」tab。
import type { CampaignScope } from "../../api/dataSources";
import { useLingXing } from "./home/lingxingContext";
import { useState } from "react";
import LingXingOptimizer from "./LingXingOptimizer";
import LingXingAutomation from "./LingXingAutomation";
import { Segmented } from "../../components/ds";

export default function LingXingSuggest({ storeSid, onGoTickets, lead, scope }: {
  scope:CampaignScope|"settlement";
  storeSid?: string; onGoTickets: (firstId?: string) => void;
  /** 上一级的视图切换（看板 / 优化建议），和这里的子视图放在同一行。 */
  lead?: React.ReactNode;
}) {
  const {warehouse}=useLingXing();
  const [sub, setSub] = useState<"engine" | "ai">("engine");
  return (
    <div className="dsx-stack">
      <div className="ads-toolbar">
        <div className="dsx-toolbar-start">
          {lead}
          {lead && !warehouse && <span className="dsx-vsep" />}
          {!warehouse && <Segmented<"engine" | "ai"> value={sub} onChange={setSub}
            options={[{ value: "engine", label: "规则引擎" }, { value: "ai", label: "AI 分析" }]} />}
        </div>
      </div>
      <div key={sub} className="dsx-enter">
        {sub === "engine"
          ? <LingXingOptimizer scope={scope} storeSid={storeSid} onGoTickets={onGoTickets} />
          : <LingXingAutomation onGoTickets={onGoTickets} />}
      </div>
    </div>
  );
}
