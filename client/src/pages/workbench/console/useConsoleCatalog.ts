/**
 * 任务台的「目录」：技能、预设、主脑模型与 agent 版本能力、@ 可引用的资料、工作区。
 *
 * 全是进页面取一次、取不到也不影响对话的东西 —— 每一项失败都只让对应的那个控件
 * 退化（芯片显示英文名 / 没有 @ 菜单 / 模型位只读），不打扰用户。
 * 从 Console.tsx 拆出（2026-12-09）。
 */
import { useCallback, useEffect, useState } from "react";
import {
  consolePresets,
  consoleSessions,
  consoleWorkspaceCreate,
  notifyConsoleSessionsChanged,
  type ConsolePreset,
} from "../../../api/consoleSessions";
import { ivyeaAgentStatus, ivyeaOpsTools, ivyeaSkills, type IvyeaSkillInfo } from "../../../api/ivyeaAgentAdmin";
import { ivyeaKnowledgeFiles } from "../../../api/ivyeaKnowledge";
import type { ComposerRef } from "../../../components/console/Composer";
import { primeOpsToolLabels } from "../../../lib/stepLabels";
import { errText } from "../../../lib/errText";
import { atLeast } from "../consoleModel";

import type { ToastTone } from "../../../components/toast";

export type Notify = (tone: ToastTone, text: string) => void;

export function useConsoleCatalog(notify: Notify) {
  const [skills, setSkills] = useState<IvyeaSkillInfo[]>([]);
  const [presets, setPresets] = useState<ConsolePreset[]>([]);
  const [model, setModel] = useState("");
  /** agent 认不认 payload.model（≥ v1.15.4）。老版本会忽略它 —— 那就别给假开关。 */
  const [modelSwitchable, setModelSwitchable] = useState(false);
  /**
   * 这台机器上的 agent 认不认识 `attachments`（≥ v1.15.3）。
   * 认识：附图的文字版进 user 消息，跟着历史走；不认识：退回老路子塞 system。
   */
  const [agentTakesAttachments, setAgentTakesAttachments] = useState(false);
  const [references, setReferences] = useState<ComposerRef[]>([]);
  const [workspaces, setWorkspaces] = useState<string[]>(["默认工作区"]);
  const [wsPaths, setWsPaths] = useState<Record<string, string>>({});

  useEffect(() => {
    let alive = true;
    ivyeaOpsTools()
      .then((d) => { if (alive && d?.tools) primeOpsToolLabels(d.tools); })
      .catch(() => void 0);   // 目录拿不到只是芯片显示英文名，不影响对话
    ivyeaSkills()
      .then((d) => { if (alive && Array.isArray(d?.skills)) setSkills(d.skills); })
      .catch(() => void 0);
    consolePresets()
      .then((d) => { if (alive) setPresets(d); })
      .catch(() => void 0);   // 没有预设不影响开一轮
    // 当前主脑模型 + agent 版本：≥ v1.15.4 认 payload.model，那枚 chip 才是真的选择器。
    ivyeaAgentStatus()
      .then((d) => {
        if (!alive) return;
        const m = (d?.health as any)?.model || {};
        setModel(String(m.model || m.label || ""));
        const ver = String((d?.health as any)?.version || "");
        setAgentTakesAttachments(atLeast(ver, "1.15.3"));
        setModelSwitchable(atLeast(ver, "1.15.4"));
      })
      .catch(() => void 0);
    // @ 可引用的东西：知识卡 + 上传件。取不到就没有 @ 菜单，不影响别的。
    ivyeaKnowledgeFiles(200)
      .then((d) => {
        if (!alive) return;
        const cards = (d.cards || []).map((c) => ({ id: c.id, title: c.title || c.id, path: c.path || "" }))
          .filter((c) => c.path);
        const ups = (d.uploads || []).map((u) => ({ id: u.path, title: u.name, path: u.path }));
        setReferences([...cards, ...ups].slice(0, 300));
      })
      .catch(() => void 0);
    consoleSessions()
      .then((d) => {
        if (!alive) return;
        const names = (d.workspaces || []).map((w) => w.name);
        if (names.length) setWorkspaces(names);
        setWsPaths(Object.fromEntries((d.workspaces || []).map((w) => [w.name, w.path || ""])));
      })
      .catch(() => void 0);
    return () => { alive = false; };
  }, []);

  /**
   * 选一个目录建工作区，名字取目录名（重名自动加序号）。建好回调 onCreated(名字)，
   * 让输入框切过去。
   */
  const createWorkspace = useCallback(async (path: string, onCreated: (name: string) => void) => {
    const base = path.split(/[\\/]/).filter(Boolean).pop() || "工作区";
    let name = base;
    for (let n = 2; workspaces.includes(name); n++) name = `${base} ${n}`;
    try {
      await consoleWorkspaceCreate(name, path);
      const d = await consoleSessions();
      const rows = d.workspaces || [];
      if (rows.length) setWorkspaces(rows.map((w) => w.name));
      setWsPaths(Object.fromEntries(rows.map((w) => [w.name, w.path || ""])));
      onCreated(name);
      notifyConsoleSessionsChanged();
      notify("success", `已建好并切到「${name}」`);
    } catch (e) {
      notify("error", errText(e, "没有建成"));
    }
  }, [workspaces, notify]);

  return {
    skills, presets, model, setModel, modelSwitchable, agentTakesAttachments,
    references, workspaces, wsPaths, createWorkspace,
  };
}
