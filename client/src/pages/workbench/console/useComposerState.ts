/**
 * 输入框这一侧的状态：输入框的值（工作区 / 档位 / 技能 / 人设…）、本会话选的主脑、@ 引用、附图，
 * 以及偏好落盘、点正文里的图收进输入框、把选中的模型设成全局默认。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { ComposerRef, ComposerValue } from "../../../components/console/Composer";
import { splitModelId } from "../../../components/console/ModelPicker";
import { getSettings, patchSettings } from "../../../api/settings";
import { errText } from "../../../lib/errText";
import { PREFS_KEY, loadPrefs, type Prefs } from "../consoleModel";
import type { Notify } from "./useConsoleCatalog";

export function useComposerState(notify: Notify, setModel: (m: string) => void) {
  const prefs = useRef<Prefs>(loadPrefs());
  const [composer, setComposer] = useState<ComposerValue>({ text: "", ...prefs.current });
  /**
   * 本会话选中的主脑（`provider:model`），逐轮下发。"" = 跟随 agent 的全局主脑。
   *
   * 刻意**不改全局**：agent 的模型是全局设置，真按全局切会把 ops 的其他用户和
   * 正在跑的定时任务一起换掉。想改全局走模型面板里的「设为默认」。
   */
  const [modelPick, setModelPick] = useState(prefs.current.model || "");
  const [picked, setPicked] = useState<ComposerRef[]>([]);
  const [images, setImages] = useState<string[]>([]);

  const patch = useCallback((p: Partial<ComposerValue>) => setComposer((c) => ({ ...c, ...p })), []);

  /**
   * 点正文里的图 → 收进输入框，作为下一轮的原图。
   *
   * 用事件委托而不是给 MarkdownReport 传回调：那个渲染器是七八个板块共用的纯展示
   * 组件，不该认识任务台。它只在图上留了 `data-md-img`，谁想用谁自己接。
   */
  const pickAnswerImage = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const src = (e.target as HTMLElement)?.dataset?.mdImg;
    if (!src) return;
    setImages((prev) => {
      if (prev.includes(src)) return prev;
      if (prev.length >= 4) {
        notify("warn", "最多带 4 张图，先去掉一张再选。");
        return prev;
      }
      notify("success", "已把这张图放进输入框，说一下要怎么改。");
      return [...prev, src];
    });
  }, [notify]);

  /**
   * 把选中的模型写成**全局默认**（写 ops 的系统配置，再由后端下推给 agent）。
   *
   * 换 provider 时必须把 ops 存的那把 key 一起清空 —— sync_model_settings 会把
   * `ivyea_agent_api_key` 推成**新 provider** 对应的环境变量：拿 A 家的 key 覆盖
   * B 家的，B 家原本配好的 key 就这么没了，而且毫无征兆。清空只是"不再下推"，
   * agent 自己 .env 里各家已有的 key 一个都不动。
   */
  const setModelAsDefault = useCallback(async (id: string) => {
    const { provider, model } = splitModelId(id);
    if (!provider || !model) return;
    try {
      const cur = await getSettings();
      const changingProvider = String(cur?.settings?.ivyea_agent_provider || "") !== provider;
      await patchSettings({
        ivyea_agent_provider: provider,
        ivyea_agent_model: model,
        ...(changingProvider ? { ivyea_agent_api_key: "", ivyea_agent_base_url: "" } : {}),
      });
      // 已经是默认了，就不该再逐轮覆盖 —— 留着的话用户以后改了默认却不生效。
      setModelPick("");
      setModel(model);
      notify("success", `已把 ${model} 设为默认主脑（对所有用户和定时任务生效）`);
    } catch (e: any) {
      notify("error", errText(e, "设为默认失败"));
    }
  }, [notify, setModel]);

  return {
    prefs, composer, setComposer, patch, modelPick, setModelPick,
    picked, setPicked, images, setImages, pickAnswerImage, setModelAsDefault,
  };
}

/** 偏好落盘。followUps 必须带上：这是**整体覆盖**写回，漏一个字段就等于每次改工作区/档位
 *  都顺手把那个开关重置回默认。 */
export function usePersistPrefs(prefs: React.MutableRefObject<Prefs>, composer: ComposerValue,
                                modelPick: string, followUps: boolean) {
  useEffect(() => {
    const next: Prefs = {
      workspace: composer.workspace,
      approval: composer.approval,
      skill: composer.skill,
      model: modelPick,
      followUps,
      preset: composer.preset || "",
      system: composer.system || "",
    };
    prefs.current = next;
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(next)); } catch { /* ignore */ }
  }, [prefs, composer.workspace, composer.approval, composer.skill, composer.preset, composer.system,
      modelPick, followUps]);
}
