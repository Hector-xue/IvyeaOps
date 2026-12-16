import { Suspense } from "react";
import type { GlobalAgentOverview } from "../../../api/globalAgent";
import type { HubSettings } from "../../../api/settings";
import { announceAgentChanged } from "../../../lib/agentEvents";
import { agentPanel, agentPanelId, type SettingsSaver, type SettingsSetter } from "./agents/registry";
import Fold, { FoldGroup } from "./Fold";

/**
 * 「智能体」一组：本机每家有自己设置的智能体一张卡（「IvyeaAgent 设置」…），卡头写它现在在不在用。
 * 哪家有、用哪个面板由探测结果的 settings_panel 决定（后端适配器给），这里不认是哪一家。
 */
export default function AgentSettingsGroup({ ov, vals, set, save, isAdmin, at }: {
  ov: GlobalAgentOverview; vals: HubSettings; set: SettingsSetter; save: SettingsSaver; isAdmin: boolean;
  /** 深链命中的分区 id（命中的那张以展开态渲染） */
  at: (id: string) => boolean;
}) {
  const current = ov.items.find((r) => r.selected);
  const rows = ov.items.filter((r) => r.installed && agentPanel(r.settings_panel));
  if (!rows.length) return null;
  return (
    <FoldGroup id="agents-group" title="智能体">
      {rows.map((row) => {
        const panel = agentPanel(row.settings_panel)!;
        const id = agentPanelId(row.settings_panel!);
        const state = row.selected ? "在用" : "没在用";
        return (
          <Fold key={row.id} id={id} title={`${row.label} 设置`} defaultOpen={at(id)}
            summary={<><span className={"agp-use" + (row.selected ? " on" : "")}>{state}</span>{panel.summary(row)}</>}>
            <Suspense fallback={<div className="skeleton line lg" />}>
              {/* 改了模型 / Key：广播一下，全局智能体卡、任务台模型位、这一组的卡头都重读 */}
              <panel.Component vals={vals} set={set} save={save} isAdmin={isAdmin} row={row} current={current}
                onChanged={announceAgentChanged} />
            </Suspense>
          </Fold>
        );
      })}
    </FoldGroup>
  );
}
