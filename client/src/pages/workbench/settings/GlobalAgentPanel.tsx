import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import type { GlobalAgentOverview } from "../../../api/globalAgent";
import type { HubSettings } from "../../../api/settings";
import { agentPanel, agentPanelId, type SettingsSaver, type SettingsSetter } from "./agents/registry";
import { onAgentChanged } from "../../../lib/agentEvents";
import { HS_FOLD_OPEN_EVENT } from "../../../lib/settingsNav";
import AgentsSection from "./AgentsSection";

/**
 * 「全局智能体」连接卡展开后的内容：本机有哪几家、选谁当全局、实测、接共享层、各家用哪个模型。
 *
 * 卡头那行「已连接 Claude Code · opus」说的就是这里选中的那一家 —— 以前这张卡叫「AI 模型」，
 * 卡头写全局智能体的状态、下面却是 IvyeaAgent 的厂商 / Key 表单，两件事挤在一起（2026-12-15）。
 * 现在只属于某一家的设置放在那一家自己的卡里（settings/agents/registry）；全局选的那家还没配好时
 * （首启向导里最常见：默认 IvyeaAgent、还没填模型）就地展开它的设置，配好了只留一个去它那张卡的入口。
 */
export default function GlobalAgentPanel({ vals, set, save, isAdmin, inWizard, onCheck }: {
  vals: HubSettings; set: SettingsSetter; save: SettingsSaver; isAdmin: boolean;
  /** 首启向导里：下面没有各家的设置卡，入口链接不显示 */
  inWizard?: boolean;
  /** 全局换了一家 / 那一家的设置改了：重查连接卡 */
  onCheck: (deep: boolean) => Promise<void>;
}) {
  const [ov, setOv] = useState<GlobalAgentOverview | null>(null);
  const [refresh, setRefresh] = useState(0);
  const lastCurrent = useRef("");

  const onOverview = useCallback((d: GlobalAgentOverview) => {
    setOv(d);
    // 换了全局：卡头那行要立刻换成新的那一家（后端缓存已按「查的是不是现在这家」作废）
    if (lastCurrent.current && lastCurrent.current !== d.current) void onCheck(false);
    lastCurrent.current = d.current;
  }, [onCheck]);

  useEffect(() => onAgentChanged(() => setRefresh((n) => n + 1)), []);

  if (!isAdmin) {
    return <div className="hs-hint">全局智能体由管理员选择。上面这一行是它现在的状态；连不上时请管理员到这里检查。</div>;
  }

  const cur = ov?.items.find((r) => r.selected);
  const panel = agentPanel(cur?.settings_panel);
  return (
    <div className="cnx-form gap">
      <AgentsSection onOverview={onOverview} refresh={refresh} />
      {cur && panel && cur.settings_panel && (!cur.ready ? (
        <div className="gap-own">
          <div className="gap-own-hd"><b>{cur.label} 还没配好</b><span>{cur.problem}</span></div>
          <Suspense fallback={<div className="skeleton line lg" />}>
            <panel.Component vals={vals} set={set} save={save} isAdmin={isAdmin} row={cur} current={cur}
              onChanged={() => { setRefresh((n) => n + 1); void onCheck(true); }} />
          </Suspense>
        </div>
      ) : !inWizard && (
        <p className="hs-hint gap-link">
          {cur.label} 自己的模型、服务和订阅登录在下面的「{cur.label} 设置」卡里。
          <button type="button" className="agx-link" onClick={() => {
            const id = agentPanelId(cur.settings_panel!);
            window.dispatchEvent(new CustomEvent(HS_FOLD_OPEN_EVENT, { detail: id }));
            window.setTimeout(() => document.getElementById(id)?.scrollIntoView({ block: "start", behavior: "smooth" }), 60);
          }}>去看看</button>
        </p>
      ))}
    </div>
  );
}
