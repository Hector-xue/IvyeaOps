/**
 * 「某一家智能体自己的设置」面板注册表。
 *
 * 全局智能体卡只管选谁、实测、接共享层；每家只属于自己的设置（IvyeaAgent 的模型和 API Key、服务地址、
 * 订阅登录…）放在它自己的卡里。哪一家有面板由后端探测结果的 `settings_panel` 说（适配器给），界面按名字
 * 从这里取（放在设置页目录里：面板是页面组件，通用层 lib/ 不许引用页面）—— 不按「是哪一家」分叉（ADR-0064）。加一家的设置 = 写一个面板组件 + 这里一行。
 */
import type { ComponentType, LazyExoticComponent } from "react";
import type { HubSettings } from "../../../../api/settings";
import type { AgentRow } from "../../../../api/globalAgent";
import { lazyRetry } from "../../../../lib/lazyRetry";

export type SettingsSetter = <K extends keyof HubSettings>(k: K, v: HubSettings[K]) => void;
export type SettingsSaver = (keys: (keyof HubSettings)[], vals: Partial<HubSettings>) => Promise<void>;

export interface AgentPanelProps {
  vals: HubSettings;
  set: SettingsSetter;
  save: SettingsSaver;
  isAdmin: boolean;
  /** 这一家的探测结果 */
  row: AgentRow;
  /** 现在的全局智能体（可能就是 row） */
  current?: AgentRow;
  /** 保存了会影响探测结果的东西（模型、Key、服务地址）后调：外面重新探测、刷新连接卡 */
  onChanged?: () => void;
}

export interface AgentPanel {
  /** 卡片标题里「xx 设置」的 xx 之外那句摘要：给定探测结果，返回一句话 */
  summary: (row: AgentRow) => string;
  Component: LazyExoticComponent<ComponentType<AgentPanelProps>>;
}

const PANELS: Record<string, AgentPanel> = {
  "ivyea-agent": {
    summary: (r) => [r.provider, r.model].filter(Boolean).join(" · ") || (r.ready ? "已就绪" : "还没配模型"),
    Component: lazyRetry(() => import("./IvyeaAgentSettings")),
  },
};

export function agentPanel(name: string | undefined): AgentPanel | null {
  return (name && PANELS[name]) || null;
}

/** 这一家的设置卡（折叠项）的 id：深链、目录跳转都用它。 */
export function agentPanelId(name: string): string {
  return `agent-${name}`;
}
