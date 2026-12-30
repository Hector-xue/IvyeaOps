/**
 * 任务台输入器 —— 对标 MyLevis 底部那一行 chip：
 *   `+ | 默认工作区 ▾ | 默认审批 ▾ | 广告分析规划助手 ▾ | gpt-5.6-sol ▾ | ➤`
 *
 * 这些 chip 不是装饰：每一枚都直接映射到 agent serve 的 chat payload 字段
 * （workspace / plan_mode+approval / skill / model），选了就真的按那个跑 ——
 * 包括最右那枚模型芯片：它下发 payload.model，只对这条会话生效。
 */
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import ImageAction from "../ImageAction";
import { copyFilePath, fileSize } from "../../api/fileTransfer";
import { fmtClock } from "../../api/media";
import Icon from "../Icon";
import { useToast } from "../toast";
import ChipMenu from "./ChipMenu";
import EffortPicker from "./EffortPicker";
import {
  APPROVAL_MODES,
  APPROVAL_INFO,
  approvalFromWire,
  approvalPayload,
  type ApprovalMode,
} from "../../lib/approvalModes";
import type { ConsolePreset } from "../../api/consoleSessions";
import type { IvyeaSkillInfo } from "../../api/ivyeaAgentAdmin";
import ModelPicker from "./ModelPicker";
import { openLightbox } from "../../lib/lightbox";

/** `@` 引用的一条：把知识库里的东西真的带进本轮，而不只是在文字里提一嘴。 */
/**
 * 一份会话附件：只给这一轮对话用的文档，**不进知识库**。
 *
 * `text` 是 agent 抽出来的正文（发送时作为 attachment 带下去），`file` 留着是为了
 * 用户临时改主意点「收进知识库」时还能把原件传上去 —— 抽完正文就丢掉原件的话，
 * 那个按钮就只能让他重新选一次文件。
 */
export type ComposerDoc = { name: string; text: string; chars: number;
                            truncated: boolean; url: string; file: File;
                            path?: string; size?: number; original_only?: boolean; warnings?: string[];
                            uploading?: number;
                            /** 视频附件：处理进度和关键帧（处理完 text 才是那份「视频档案」） */
                            video?: { id: string; status: string; step: string; duration: number;
                                      frames: { t: number; url: string }[]; transcriptChars: number; note: string };
                            /** 前端自己认这条附件用的（视频处理中要原地更新它） */
                            _key?: string };

export type ComposerRef = { id: string; title: string; path: string };

/**
 * `/` 菜单里的一条命令。
 *
 * keywords：**中文标签之外**的可搜词。菜单是按标签模糊匹配的，而 `/model` 这类
 * 命令的标签是中文 —— 用户照着 CLI 的习惯打 `/model`，匹配不上就是一个空菜单
 * （看起来像这条命令根本不存在）。
 */
type SlashItem = { key: string; label: string; hint?: string; keywords?: string; run: () => void };

/*
 * 审批三档的定义搬到了 lib/approvalModes —— 任务台、能力市场的预设表、这里三处
 * 都要用同一套档位，各写一份必然走偏。这里只做转出口，老的引用路径不用改。
 */
export { APPROVAL_MODES, approvalPayload };
export type { ApprovalMode };

export type ComposerValue = {
  text: string;
  workspace: string;
  approval: ApprovalMode;
  /**
   * 目标模式：这句话是**一个要达成的目标**，不是一次问答。
   *
   * 开着的时候 agent 先把它拆成可验收的标准，然后规划 → 执行 → 真实测试 → 修 →
   * 再测，逐条验收通过才收尾；没达成会自己接着干，直到你喊停或撞成本闸。
   * 审批档位由用户独立选择，切回只读时同步关闭目标模式。
   */
  goal?: boolean;
  skill: string;
  /** 套用的预设名。只用来显示那枚芯片，让人知道现在带着谁的人设在跑。 */
  preset?: string;
  /** 预设携带的人设，会整段并进这一轮的系统提示。 */
  system?: string;
};

export default function Composer({
  value,
  onChange,
  onSubmit,
  onBot,
  botEnabled,
  openingBot,
  onFollowUp,
  onStop,
  stopping,
  onAttach,
  busy,
  queue = [],
  onQueueRemove,
  skills,
  workspaces,
  workspacePaths,
  onNewWorkspace,
  references = [],
  picked = [],
  onPickedChange,
  scenes = [],
  presets = [],
  onNewTask,
  images = [],
  onImagesChange,
  docs = [],
  onDocsChange,
  onDocToKnowledge,
  modelLabel,
  modelLockedHint,
  modelValue = "",
  onModelChange,
  tuning,
  modelSwitchable = false,
  onModelSettings,
  onModelDefault,
  placeholder = "告诉 Ivyea 你想做什么，剩下的交给我……",
  autoFocus,
  compact,
  attaching,
}: {
  value: ComposerValue;
  onChange: (patch: Partial<ComposerValue>) => void;
  onSubmit: () => void;
  onBot?: (goal: string) => void;
  botEnabled?: boolean;
  openingBot?: boolean;
  /**
   * 轮次**跑着的时候**又说了一句话。给了它，忙碌中的发送键就还是发送键 ——
   * 任务跑起来就闭麦是这个输入框以前最大的毛病：想补一句"顺便把 X 也改了"，
   * 只能干等几十分钟或者掐掉重说。不给则退回老行为（忙碌时不能发）。
   */
  onFollowUp?: (text: string) => void;
  onStop?: () => void;
  /** 正在请求 agent 停这一轮 —— 按钮转成等待态，防连点。 */
  stopping?: boolean;
  onAttach?: (file: File, originalOnly?: boolean) => void;
  busy?: boolean;
  /** 已经说出去、但还没被这一轮读到的追加指令。 */
  queue?: { id: string; text: string; state: "sending" | "injected" | "queued" }[];
  onQueueRemove?: (id: string) => void;
  skills: IvyeaSkillInfo[];
  workspaces: string[];
  /** 工作区 → 绑的目录，菜单里当副标题。 */
  workspacePaths?: Record<string, string>;
  /** 点了下拉里的「新建工作区…」。由 Console 弹出创建流程。 */
  onNewWorkspace?: () => void;
  /** @ 可引用的知识库条目（卡片/上传件）。 */
  references?: ComposerRef[];
  /** 已选中的引用；提交时由任务台取正文带进本轮。 */
  picked?: ComposerRef[];
  onPickedChange?: (next: ComposerRef[]) => void;
  /** / 菜单里的场景（点一下填提示词）。 */
  scenes?: { label: string; prompt: string }[];
  /** 智能体预设：一下把技能+审批+工作区三样一起设好。 */
  presets?: ConsolePreset[];
  onNewTask?: () => void;
  /** 待发送的图片（data URI）。粘贴/拖入即入列，发送时由任务台读成文字带下去。 */
  images?: string[];
  onImagesChange?: (next: string[]) => void;
  /**
   * 这一轮要带下去的**会话附件**（文档）。只属于这次对话，**没有进知识库**。
   *
   * 和 `references`/`picked`（@ 引用知识库条目）是两回事：那些是库里已有的东西，
   * 这些是刚传上来、用完就没的。用户的原话是「有些文件只是会话的时候用，
   * 并不需要纳入知识库」。
   */
  docs?: ComposerDoc[];
  onDocsChange?: (next: ComposerDoc[]) => void;
  /** 点了某个附件上的「收进知识库」—— 那是显式动作，不是默认行为。 */
  onDocToKnowledge?: (index: number) => void;
  /**
   * 当前**实际生效**的主脑模型显示名（来自 /health 或本轮 start 事件）。
   *
   * 这里曾经只显示不可切：那时 agent 的模型是纯全局配置，做成下拉框会是个点了
   * 没反应的假开关。agent ≥ v1.15.4 支持按轮次指定模型后才真的可切 —— 所以
   * modelSwitchable 为假（老 agent）时仍然只跳「系统配置」，不给假开关。
   */
  modelLabel: string;
  /** 模型位只读时的原因（见 ModelPicker.lockedHint）。 */
  modelLockedHint?: string;
  /** 本会话选中的模型 id（`provider:model`）；"" = 跟随全局。 */
  modelValue?: string;
  onModelChange?: (id: string) => void;
  modelSwitchable?: boolean;
  tuning?: {
    externalModels: string[]; known: boolean; levels: string[]; defaultEffort?: string;
    effort: string; setEffort: (v: string) => void; botEffort: string; setBotEffort: (v: string) => void;
  };
  onModelSettings: () => void;
  /** 把选中的模型写成全局默认。不给就不显示那个按钮。 */
  onModelDefault?: (id: string) => Promise<void>;
  placeholder?: string;
  autoFocus?: boolean;
  /** 会话态：贴底、少留白。 */
  compact?: boolean;
  attaching?: boolean;
}) {
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  /** `/model` 命令用它叫开模型面板 —— 计数变化即触发，不必把 open 提上来。 */
  const [modelOpen, setModelOpen] = useState(0);

  // ── `/` 命令与 `@` 引用 ────────────────────────────────────────────────────
  // 触发规则：光标前最后一个 token 以 / 或 @ 开头，且它处在行首或空白之后。
  // 这样正常打字里的 a@b、路径里的 / 都不会误触发。
  const [menu, setMenu] = useState<{ kind: "slash" | "at"; query: string; from: number } | null>(null);
  const [cursor, setCursor] = useState(0);

  const detectMenu = (text: string, caret: number) => {
    const before = text.slice(0, caret);
    const m = before.match(/(^|\s)([/@])([^\s]*)$/);
    if (!m) return null;
    return {
      kind: (m[2] === "/" ? "slash" : "at") as "slash" | "at",
      query: m[3].toLowerCase(),
      from: caret - m[3].length - 1,
    };
  };

  // 只读轮次不会执行目标。按钮和 /goal 都只改目标状态，审批由用户选择。
  const notify = useToast();
  const toggleGoal = () => {
    if (!value.goal && value.approval === "readonly") {
      notify("info", "只读时无法执行目标。请先选择审批档位，再开启目标模式。");
      return;
    }
    onChange({ goal: !value.goal });
  };

  const botMode = !!onBot && /^\s*\/bot(?:\s|$)/i.test(value.text);
  const selectBot = () => {
    const body = value.text.replace(/^\s*\/bot(?:\s+|$)/i,"");
    onChange({ text: botMode ? body : "/bot " + body });
    setMenu(null);
    taRef.current?.focus();
  };

  const slashItems: SlashItem[] = useMemo(() => {
    const items: SlashItem[] = [];
    if (botEnabled && !busy) items.push({
      key:"bot", label:"交给 Bot", keywords:"bot 工作单 拆分 数字员工",
      hint:"发送后建工作单，分卡执行和验收", run:()=>{},
    });
    // 预设排在最前：它一次把技能、审批档位、工作区三样都设好，
    // 比逐个挑省事，用户多半是奔着它来的。
    for (const p of presets) {
      items.push({
        key: "preset:" + p.name,
        label: `预设 · ${p.name}`,
        hint: [p.skill, APPROVAL_INFO[approvalFromWire(p.approval)].label, p.workspace].filter(Boolean).join(" · "),
        // 预设存的是**线上语义**（none/remote/auto），composer 用的是界面档位
        // （readonly/ask/full）。两边别混，换算统一走 approvalFromWire。
        run: () => onChange({
          skill: p.skill,
          approval: approvalFromWire(p.approval),
          ...(p.workspace ? { workspace: p.workspace } : {}),
          // 有人设才挂芯片；没写人设的预设不该凭空多出一枚
          preset: p.system ? p.name : "",
          system: p.system || "",
        }),
      });
    }
    for (const s of skills) {
      items.push({
        key: "skill:" + s.id, label: `技能 · ${s.title || s.id}`, hint: s.domain,
        run: () => onChange({ skill: s.id }),
      });
    }
    for (const sc of scenes) {
      items.push({
        key: "scene:" + sc.label, label: `场景 · ${sc.label}`,
        run: () => onChange({ text: sc.prompt }),
      });
    }
    for (const m of APPROVAL_MODES) {
      items.push({
        key: "mode:" + m.value, label: `审批 · ${m.label}`, hint: m.hint,
        run: () => onChange({ approval: m.value }),
      });
    }
    // `/goal` —— 与 IvyeaAgent CLI 的同名命令一致（终端里说"目标模式"也是这个开关）。
    items.push({
      key: "goal",
      label: value.goal ? "目标模式 · 关闭" : "目标模式 · 打开",
      keywords: "goal 目标 目标模式 达成 验收",
      hint: value.goal ? "回到普通轮次：一问一答，说完就停"
                       : "沿用当前审批档位，按验收标准逐项检查和修正",
      run: () => toggleGoal(),
    });
    // `/model` —— 和 IvyeaAgent CLI 里那条命令同名同义。终端里能这么切，
    // 网页上也该能，不然同一个产品两套操作方式。
    items.push({
      key: "model",
      label: "模型 · 切换主脑",
      keywords: "model 模型 主脑 llm",
      hint: modelSwitchable ? (modelValue ? modelValue : modelLabel) : (modelLockedHint || "当前 Agent 版本不支持，去系统配置切换"),
      run: () => (modelSwitchable ? setModelOpen((n) => n + 1) : onModelSettings()),
    });
    if (onNewTask) items.push({ key: "new", label: "新建任务", run: onNewTask });
    return items;
  }, [presets, skills, scenes, onNewTask, onChange, busy, botEnabled,
      modelSwitchable, modelValue, modelLabel, modelLockedHint, onModelSettings, value.goal, value.approval, notify]);

  const matches = useMemo(() => {
    if (!menu) return [] as { key: string; label: string; hint?: string; run: () => void }[];
    const q = menu.query;
    const pool = menu.kind === "slash"
      ? slashItems
      : references.map((r) => ({
          key: "ref:" + r.id, label: r.title, hint: r.path.split("/").pop(),
          run: () => onPickedChange?.([...picked.filter((p) => p.id !== r.id), r]),
        }));
    return pool
      .filter((it) => !q || (it.label + " " + ((it as SlashItem).keywords || "")).toLowerCase().includes(q))
      .slice(0, 8);
  }, [menu, slashItems, references, picked, onPickedChange]);

  const [active, setActive] = useState(0);
  useEffect(() => { setActive(0); }, [menu?.kind, menu?.query]);

  /** 选中一项：执行它，并把输入框里那段 `/xxx`（或 `@xxx`）替换掉。 */
  const choose = (idx: number) => {
    const it = matches[idx];
    if (!it || !menu) return;
    it.run();
    const text = value.text;
    const after = text.slice(cursor);
    const head = text.slice(0, menu.from);
    // 场景命令会自己重写整段文本，这时不要再拼接残留
    if (it.key === "bot") onChange({text:"/bot " + (head+after).trimStart()});
    else if (!it.key.startsWith("scene:")) onChange({ text: head + after });
    setMenu(null);
  };

  useEffect(() => {
    if (autoFocus) taRef.current?.focus();
  }, [autoFocus]);

  /**
   * 自适应高度：最多长到 8 行，超过就内部滚动。
   *
   * 两个坑，都踩过：
   * ① **量之前必须先把 min-height 摘掉。** scrollHeight 取的是 max(内容, 盒子内高)，
   *    首屏那只输入框有 min-height:72px，量出来的永远是 72 起步 —— 而不是内容的高度。
   * ② **不能再由这个高度反推 rows。** 上一版还顺手 `setRows(next/20)`：rows 抬高了
   *    盒子的固有高度 → 下一次量到更大的 scrollHeight → rows 又变大……每敲一个字
   *    输入框就长一截（实测 106→132→185px，最后顶到 200 上限）。高度这里已经显式
   *    设了，rows 恒为 1 就够。
   */
  useEffect(() => {
    const el = taRef.current;
    if (!el) return;
    const keepMin = el.style.minHeight;
    el.style.minHeight = "0px";
    el.style.height = "auto";
    const next = Math.min(el.scrollHeight, compact ? 160 : 200);
    el.style.height = next + "px";
    el.style.minHeight = keepMin;   // 交还给 CSS：真正的下限还是它说了算
  }, [value.text, compact]);

  const canFollowUp = Boolean(busy && onFollowUp);

  const submit = () => {
    const text = value.text.trim();
    if (!text || openingBot || attaching) return;
    if (botMode) {
      if (!busy) onBot?.(text.slice(4).trim());
      return;
    }
    if (busy) {
      // 跑着的时候按发送 = 追加指令。能真插进这一轮就插（agent 在两个工具步之间
      // 读走），插不进去就排到本轮结束后发 —— 由 Console 判定并在队列条上说清楚。
      if (!onFollowUp) return;
      onFollowUp(text);
      onChange({ text: "" });
      return;
    }
    onSubmit();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // 正在打 / 或 @ 时，回车一律归菜单 —— **哪怕一个都没匹配上**。
    // 否则输入 `/预算` 这种没命中的查询，回车会把这行原文当消息发出去
    // （实测踩到）。没匹配时回车只是收起菜单，让人接着改。
    if (menu) {
      if (e.key === "Escape") { e.preventDefault(); setMenu(null); return; }
      if (matches.length) {
        if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => (i + 1) % matches.length); return; }
        if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => (i - 1 + matches.length) % matches.length); return; }
        if ((e.key === "Enter" || e.key === "Tab") && !e.nativeEvent.isComposing) {
          e.preventDefault(); choose(active); return;
        }
      } else if (e.key === "Enter" && !e.nativeEvent.isComposing) {
        e.preventDefault(); setMenu(null); return;
      }
    }
    // Enter 发送 / Shift+Enter 换行 —— 与站内其它输入框（AI 问答、市场调研）一致。
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const onInput = (e: ChangeEvent<HTMLTextAreaElement>) => {
    const caret = e.target.selectionStart ?? e.target.value.length;
    setCursor(caret);
    setMenu(detectMenu(e.target.value, caret));
    onChange({ text: e.target.value });
  };

  const MAX_IMAGES = 4;

  const addImageFiles = (files: File[]) => {
    if (!onImagesChange) return;
    const pics = files.filter((f) => f.type.startsWith("image/"));
    if (!pics.length) return;
    const room = MAX_IMAGES - images.length;
    Promise.all(pics.slice(0, Math.max(0, room)).map((f) => new Promise<string>((res, rej) => {
      const r = new FileReader();
      r.onload = () => res(String(r.result || ""));
      r.onerror = rej;
      r.readAsDataURL(f);
    }))).then((uris) => onImagesChange([...images, ...uris.filter(Boolean)]))
      .catch(() => notify("error", "图片读取失败，请重新选择"));
  };

  const addFiles = (files: File[]) => {
    if (!files.length) return;
    const room = Math.max(0, 4 - images.length - docs.length);
    if (files.length > room) notify("warn", "每轮最多 4 个附件，超出的文件未上传");
    const pics: File[] = [];
    for (const file of files.slice(0, room)) {
      if (file.size > 0 && file.size <= 10 * 1024 * 1024 && /^image\/(png|jpe?g|webp|gif|bmp)$/i.test(file.type)) {
        pics.push(file);
      } else {
        onAttach?.(file);
      }
    }
    if (pics.length) addImageFiles(pics);
  };

  const onPaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (!e.clipboardData?.files.length) return;
    e.preventDefault();
    addFiles(Array.from(e.clipboardData.files));
  };

  const onDrop = (e: React.DragEvent) => {
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    addFiles(Array.from(e.dataTransfer.files));
  };

  const pickFile = (e: ChangeEvent<HTMLInputElement>) => {
    addFiles(Array.from(e.target.files || []));
    e.target.value = "";
  };

  // **新建入口放进这个下拉里**。此前它只在左栏的「工作区 +」上 —— 而用户想切
  // 工作区时点的是这里，点开却只有"默认工作区"一个选项、也没有别的出口，
  // 看起来就是个坏掉的控件。要在用户产生意图的地方给出路，而不是让他去别处找。
  const workspaceOptions = (workspaces.length ? workspaces : ["默认工作区"]).map((w) => ({
    value: w, label: w, icon: "file",
    sub: w === "默认工作区" ? "不绑目录，只在会话里工作" : workspacePaths?.[w] || undefined,
  }));

  // 档位配色：只读安静、审批放行提醒、完全放行警示。**危险的那档必须一眼看出来**，
  // 否则用户会在没意识到的情况下让 Agent 直接改线上数据。
  const approvalTone = APPROVAL_INFO[value.approval]?.tone || "calm";

  return (
    <div className={"cc-composer" + (compact ? " compact" : "")}>
      {menu && matches.length > 0 && (
        <div className="cc-menu">
          <div className="cc-menu-head">
            {menu.kind === "slash" ? "/ 命令 —— 预设 · 技能 · 场景 · 审批档位" : "@ 引用知识库内容"}
          </div>
          {matches.map((it, i) => (
            <button
              key={it.key}
              type="button"
              className={"cc-menu-item" + (i === active ? " active" : "")}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => { e.preventDefault(); choose(i); }}
            >
              <span className="cc-menu-label">{it.label}</span>
              {it.hint && <span className="cc-menu-hint">{it.hint}</span>}
            </button>
          ))}
        </div>
      )}

      {images.length > 0 && (
        <div className="cc-imgs">
          {images.map((src, i) => (
            <span className="cc-img" key={i}>
              {/* 缩略图只有 52px，看不清自己选了什么 —— 点一下看原图。 */}
              <img src={src} alt={`图片 ${i + 1}`} title="点击查看原图"
                   onClick={() => openLightbox(
                     images.map((u, j) => ({ src: u, alt: `图片 ${j + 1}` })), i)} />
              <button type="button" title="移除"
                      onClick={() => onImagesChange?.(images.filter((_, j) => j !== i))}><Icon name="x" size={12} /></button>
            </span>
          ))}
          <span className="cc-img-note">看图会先由视觉模型读成文字；说要改图就把原图直接交给作图链路</span>
        </div>
      )}

      {/*
        * 会话附件。**这一栏存在的全部意义是让"没进知识库"这件事看得见** ——
        * 此前上传任何文档都直接入库并重建索引，界面上只有一句"已加进知识库"，
        * 用户想"就这次问问"根本没有出口。所以这里既说清它的临时性，也把
        * 「收进知识库」留成一个**显式按钮**，而不是默认行为。
        */}
      {docs.length > 0 && (
        <div className="cc-docs">
          {docs.map((d, i) => d.uploading !== undefined ? (
            <span className="cc-doc" role="status" key={i}>
              <em className="cc-doc-name">{d.name}</em>
              <progress max={100} value={d.uploading} aria-label="文件上传进度"/>
              <span className="cc-doc-size">{d.uploading < 100 ? d.uploading + "%" : "正在处理"}</span>
            </span>
          ) : d.video ? (
            <span className={"cc-doc cc-video" + (d.video.status === "done" ? "" : " busy")} key={i}
                  title={d.video.status === "done" ? `${d.name}\n${d.video.note}` : d.video.step}>
              {d.video.frames.slice(0, 3).map((f) => <img key={f.url} className="cc-video-thumb" src={f.url} alt="" />)}
              {!d.video.frames.length && <Icon name="video" size={13} />}
              <em className="cc-doc-name">{d.name}</em>
              <span className="cc-doc-size">
                {d.video.status === "done"
                  ? `${fmtClock(d.video.duration)} · 看了 ${d.video.frames.length} 帧${d.video.transcriptChars ? ` · 转写 ${d.video.transcriptChars} 字` : " · 没有转写"}`
                  : <><span className="spin" />{d.video.step}</>}
              </span>
              <button type="button" title="不带这段了"
                      onClick={() => onDocsChange?.(docs.filter((_, j) => j !== i))}><Icon name="x" size={12} /></button>
            </span>
          ) : (
            <span className="cc-doc" key={i} title={d.name + (d.original_only ? " · " + (d.warnings?.[0] || "仅上传原件") : "")}>
              <Icon name="file" size={13} />
              {d.url ? (
                <a className="cc-doc-name" href={d.url + "?filename=" + encodeURIComponent(d.name)}
                   download={d.name} title={"下载原件 " + d.name}>{d.name}</a>
              ) : <em className="cc-doc-name">{d.name}</em>}
              <span className="cc-doc-size">{d.original_only ? "原件 · " + fileSize(d.size ?? d.file.size)
                : d.chars + " 字" + (d.truncated ? "·截断" : "")}</span>
              {d.path && (
                <button type="button" className="cc-doc-keep" title={d.path}
                        onClick={async () => { if (await copyFilePath(d.path!)) notify("success", "已复制服务器路径"); }}>复制路径</button>
              )}
              {onDocToKnowledge && !d.original_only && (
                <button type="button" className="cc-doc-keep" title="这份要长期留着，收进知识库"
                        onClick={() => onDocToKnowledge(i)}>收进知识库</button>
              )}
              <button type="button" title="不带这份了"
                      onClick={() => onDocsChange?.(docs.filter((_, j) => j !== i))}><Icon name="x" size={12} /></button>
            </span>
          ))}
          <span className="cc-img-note">仅用于这次对话，未加入知识库</span>
        </div>
      )}

      {picked.length > 0 && (
        <div className="cc-refs">
          {picked.map((r) => (
            <span className="cc-ref" key={r.id} title={r.path}>
              <i>@</i>{r.title}
              <button type="button" onClick={() => onPickedChange?.(picked.filter((p) => p.id !== r.id))}><Icon name="x" size={12} /></button>
            </span>
          ))}
        </div>
      )}

      {queue.length > 0 && (
        /*
         * 说出去的话去哪了，必须看得见。三种状态分得很清：正在送、已经插进这一轮
         * （模型下一步就看得见）、排到本轮结束后发。没有这条，用户在跑着的时候
         * 补一句就成了往井里扔石头 —— 不知道进没进去、什么时候起作用。
         */
        <div className="cc-queue">
          {queue.map((q) => (
            <span key={q.id} className={"cc-queue-item is-" + q.state} title={q.text}>
              <i className="cc-queue-dot" />
              <em>{q.state === "injected" ? "已插入本轮"
                : q.state === "queued" ? "本轮结束后发" : "正在送…"}</em>
              <span className="cc-queue-text">{q.text}</span>
              {q.state === "queued" && onQueueRemove && (
                <button type="button" title="不发了" onClick={() => onQueueRemove(q.id)}><Icon name="x" size={12} /></button>
              )}
            </span>
          ))}
        </div>
      )}

      {botMode && <div className="cc-bot-info" role="status">
        <Icon name="bots" size={15}/><span>{busy ? "这轮完成后可交给 Bot" : "发送后拆卡执行。只带本次输入和附件，写入前仍需批准。"}</span>
        <button type="button" disabled={openingBot} onClick={selectBot}>取消</button>
      </div>}
      <textarea
        ref={taRef}
        readOnly={openingBot}
        className="cc-input scroll-thin"
        value={value.text}
        placeholder={canFollowUp ? "正在跑…… 想补一句就直接说，会插进这一轮" : placeholder}
        rows={1}
        onChange={onInput}
        onKeyDown={onKeyDown}
        onPaste={onPaste}
        onDrop={onDrop}
        onDragOver={(e) => e.preventDefault()}
        onBlur={() => window.setTimeout(() => setMenu(null), 120)}
      />
      {/* 桌面端左右分组，手机任务台两组上下排在发送键左侧。 */}
      <div className="cc-bar">
        <div className="cc-bar-left">
          <button
            type="button"
            className="cc-chip cc-chip-icon"
            aria-label="添加附件"
            title="上传任意文件，单个最大 300 MB。支持拖入或粘贴"
            onClick={() => fileRef.current?.click()}
            disabled={!onAttach || attaching}
          >
            {attaching ? <span className="spin" /> : <Icon name="attach" size={15} />}
          </button>
          <input ref={fileRef} type="file" multiple style={{ display: "none" }} onChange={pickFile} />
          <ImageAction compact prompt={value.text} images={images}/>

          {botMode ? <span className="cc-bot-active"><Icon name="bots" size={15}/>交给 Bot</span> : <>
          <ChipMenu
            className="cc-chip-ws"
            icon="file"
            label={value.workspace}
            title="工作区：Agent 在哪个目录里读写文件"
            value={value.workspace}
            onChange={(v) => onChange({ workspace: v })}
            options={workspaceOptions}
            footer={onNewWorkspace ? { icon: "plus", label: "新建工作区", onClick: onNewWorkspace } : undefined}
          />
          <ChipMenu
            className={"cc-chip-mode tone-" + approvalTone}
            icon={"mode-" + value.approval}
            label={APPROVAL_INFO[value.approval].label}
            title="审批档位：Agent 能改到什么程度"
            value={value.approval}
            width={336}
            onChange={(v) => onChange({ approval: v as ApprovalMode })}
            options={APPROVAL_MODES.map((m) => ({ value: m.value, label: m.label, sub: m.hint, icon: "mode-" + m.value, tone: m.tone }))}
          />
          {/*
            * 目标模式。放在审批档位右边，因为它俩回答的是同一类问题："这一轮会
            * 怎么跑"。开着的时候必须一眼看得出来 —— 这是**唯一**一个会让 agent
            * 自己接着干下去的开关，看不见它就等于不知道自己按下了什么。
            */}
          <button
            type="button"
            className={"cc-chip cc-chip-mode cc-chip-goal" + (value.goal ? " is-on" : "")}
            aria-pressed={value.goal ? "true" : "false"}
            aria-label="目标模式"
            title={value.goal ? "关闭目标模式，保留当前审批档位" : "按目标逐项执行和验收，沿用当前审批档位"}
            onClick={toggleGoal}
          >
            <Icon name="goal" size={14} />
            <span className="cc-chip-label">目标模式</span>
          </button>
          {value.preset && (
            /*
             * 人设**必须可见**。一段看不见的系统提示在悄悄改变回答的口吻和判断标准，
             * 用户只会觉得"今天的 Agent 怪怪的"却不知道为什么。所以套用预设后摆一枚
             * 芯片说明现在带着谁，并且能一键摘掉。
             */
            <span className="cc-chip cc-chip-preset" title={value.system || value.preset}>
              <i>◉</i>
              <span>{value.preset}</span>
              <button
                type="button"
                className="cc-chip-x"
                title="取消套用这个预设的人设"
                onClick={() => onChange({ preset: "", system: "" })}
              ><Icon name="x" size={12} /></button>
            </span>
          )}
          </>}
        </div>

        <div className="cc-bar-right">
          {botEnabled && !busy && !botMode && <button type="button" className="cc-chip cc-bot-toggle" onClick={selectBot}
            aria-label="交给 Bot" title="交给 Bot（/bot）。发送后创建工作单">
            <Icon name="bots" size={15}/><span>交给 Bot</span>
          </button>}
          {!botMode && !!tuning?.externalModels.length && <span className="mp-wrap">
            <ChipMenu className={"cc-chip-model" + (modelValue ? " mp-overridden" : "")}
              title="本次对话的模型" icon="model" value={modelValue} label={modelValue || modelLabel || "默认模型"}
              options={[{ value:"", label:"跟随默认", sub:modelLabel },
                ...tuning.externalModels.map(id=>({value:id, label:id}))]}
              onChange={id=>onModelChange?.(id)} openSignal={modelOpen} />
          </span>}
          {!botMode && !tuning?.externalModels.length && <ModelPicker
            currentLabel={modelLabel}
            value={modelValue}
            onChange={(id) => onModelChange?.(id)}
            switchable={modelSwitchable}
            lockedHint={modelLockedHint}
            onOpenSettings={onModelSettings}
            onSetDefault={onModelDefault}
            openSignal={modelOpen}
          />}
          {tuning && (botMode
            ? <EffortPicker value={tuning.botEffort} onChange={tuning.setBotEffort} />
            : tuning.known && <EffortPicker value={tuning.effort} onChange={tuning.setEffort}
                levels={tuning.levels} defaultEffort={tuning.defaultEffort} />)}
          {busy && onStop && (
            /*
             * 停止**不再是主键**（跑着的时候主键是"追加发送"），但它现在是**真的
             * 停止**：agent 会在下一个模型事件/工具步边界收摊，不再烧 token。
             * 已经跑出来的内容照常留下。
             */
            <button type="button" className={"cc-stop-secondary" + (stopping ? " is-stopping" : "")}
                    onClick={onStop} disabled={stopping}
                    title={stopping ? "正在停…" : "停止这一轮（真的中止，不再烧 token；已经跑出来的内容会留下）"}>
              {stopping ? <span className="spin" /> : <Icon name="stop" size={13} strokeWidth={3} />}
            </button>
          )}
          <button
            type="button"
            className={"cc-send" + (canFollowUp ? " cc-send-followup" : "")}
            onClick={submit}
            disabled={!!attaching || openingBot || (busy && (!canFollowUp || botMode)) || !value.text.trim() || (botMode && !value.text.trim().slice(4).trim())}
            title={botMode ? "建工作单并执行" : canFollowUp ? "追加给正在跑的这一轮（Enter）" : "发送（Enter）"}
          >
            <Icon name="send" size={17} strokeWidth={2.4} />
          </button>
        </div>
      </div>
    </div>
  );
}
