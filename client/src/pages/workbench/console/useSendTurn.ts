/**
 * 发一轮：清输入框 → 造两格轮次 → 整理附件 → 流式请求 → 断链时接回活轮 / 等落盘的回答 → 收尾 → 跟进建议。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCallback, useEffect, useRef } from "react";
import { approvalPayload, type ComposerValue, type ComposerRef, type ComposerDoc } from "../../../components/console/Composer";
import { ivyeaAgentChatStream, ivyeaAwaitSessionAnswer } from "../../../api/ivyeaAgent";
import { notifyConsoleSessionsChanged } from "../../../api/consoleSessions";
import { uid, type Turn } from "../consoleModel";
import { prepareTurnInput } from "./prepareTurnInput";
import type { Notify } from "./useConsoleCatalog";
import type { LiveTurn } from "./useLiveTurn";
import type { ConsoleSession } from "./useSessionState";

export type SendDeps = {
  session: ConsoleSession;
  live: LiveTurn;
  notify: Notify;
  composer: ComposerValue;
  setComposer: React.Dispatch<React.SetStateAction<ComposerValue>>;
  modelPick: string;
  reasoningEffort: string;
  modelSwitchable: boolean;
  agentTakesAttachments: boolean;
  images: string[];
  setImages: (v: string[]) => void;
  docs: ComposerDoc[];
  setDocs: (v: ComposerDoc[]) => void;
  picked: ComposerRef[];
  setPicked: (v: ComposerRef[]) => void;
  /** 跟进建议：取一次 / 清空（两个都得是稳定引用） */
  loadFollowUps: (question: string, answer: string) => Promise<void> | void;
  setFollowUps: (v: string[]) => void;
  /** 这一轮是被停掉的 —— 收尾时据此跳过跟进建议（停止那边置位）。 */
  cancelledRef: React.MutableRefObject<boolean>;
  /** 新会话的 id 定下来了（页面模式写进地址栏，嵌入模式告诉外壳）。 */
  onNewSessionId: (id: string) => void;
};

export function useSendTurn(d: SendDeps) {
  const { session, live, notify, composer, setComposer, modelPick, modelSwitchable, reasoningEffort, agentTakesAttachments,
          images, setImages, docs, setDocs, picked, setPicked, loadFollowUps, setFollowUps,
          cancelledRef, onNewSessionId } = d;
  const { sessionId, setSessionId, busy, setBusy, setTurns, patchTurn, setUsage, abortRef } = session;
  const { makeTurnStream, followLive } = live;
  /** 刚发出的那条问题：下一次渲染时把它滚到视野顶端（见 usePinNewQuestion）。 */
  const pendingTopRef = useRef<string>("");

  const send = useCallback(async (raw?: string) => {
    const text = (raw ?? composer.text).trim();
    if (!text || busy) return;
    if (docs.some(d => d.uploading !== undefined)) return notify("warn", "请等附件上传完成再发送");
    // 视频还在看：现在发出去它就只是一个空附件（智能体会以为你给了材料）。等它看完。
    if (docs.some((d) => d.video && d.video.status !== "done")) {
      notify("warn", "视频还在处理，看完了再发（胶囊上有进度）");
      return;
    }

    setFollowUps([]);
    setComposer((c) => ({ ...c, text: "" }));
    // 图和 @ 引用都是**这一轮**的东西，和文字一起清空。
    // 原来清在这个函数的末尾，于是：一轮动辄几分钟，这几分钟里图还挂在输入框上
    // （用户原话："文字出去了，但是图还显示在输入框里面"）；而中止/断链那两个
    // 分支中途 return，压根走不到那行清理，图就一直粘在下一轮上。
    // 后面用的是这几个局部快照，清 state 不影响这一轮要发的内容。
    const sentImages = images;
    const sentDocs = docs;
    const sentPicked = picked;
    setImages([]);
    setDocs([]);          // 同理：附件也别粘在下一轮上
    setPicked([]);
    const userTurn: Turn = {
      id: uid(), role: "user", text, images: sentImages,
      // 本轮发出去的附件名留在这一格里。刷新之后是从存档里按注入段落还原的
      // （sessionRestore.attachedDocs），两条路要显示成同一个样子。
      ...(sentDocs.length ? { docs: sentDocs.map((x) => ({ name: x.name, url: x.url })) } : {}),
      at: Date.now(),
    };
    const aiId = uid();
    const aiTurn: Turn = {
      id: aiId, role: "assistant", text: "", steps: [], skills: [], approvals: [], running: true,
      metrics: { startedAt: Date.now() },
    };
    setTurns((prev) => [...prev, userTurn, aiTurn]);
    setBusy(true);
    // **把刚发出的问题顶到视野上方**，答案在它下面生长 —— 这是主流对话产品的
    // 做法，也是"我发的问题看不到了"的正解：原先直接钉在最底部，长回答一出来
    // 就把问题和执行过程顶出屏幕，而那时候滚动又被强制拽回底部，翻都翻不上去。
    pendingTopRef.current = userTurn.id;

    const input = await prepareTurnInput({
      picked: sentPicked, images: sentImages, docs: sentDocs, agentTakesAttachments, notify,
    });

    const startedAt = Date.now();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    let liveSid = sessionId;
    /** 断链后从落盘里捞回来的回答（正常路径下是空的，正文在 stream.text()）。 */
    let recovered = "";
    const sentAt = Math.floor(Date.now() / 1000);
    const { plan_mode, approval } = approvalPayload(composer.approval);
    const tick = window.setInterval(() => patchTurn(aiId, { elapsedMs: Date.now() - startedAt }), 250);

    // 事件 → 界面状态只此一份（lib/turnStream）。**从别处接进这一轮时走的是同一份**。
    const stream = makeTurnStream(aiId, {
      onSessionId: (id) => {
        // 新会话要**立刻**进左栏。原来只在整轮跑完时广播一次，而一轮动辄几分钟 ——
        // 这段时间里左栏看不见这条会话，用户只能刷新整页才看到它。
        if (id !== liveSid) notifyConsoleSessionsChanged(id);
        liveSid = id;
        setSessionId(id);
        onNewSessionId(id);
      },
      onFinal: (x) => {
        if (x?.session_id) setSessionId(x.session_id);
        if (x?.usage) setUsage(x.usage);
      },
      onCancelled: () => { cancelledRef.current = true; },
    });

    try {
      await ivyeaAgentChatStream(
        {
          message: text,
          session_id: sessionId || undefined,
          workspace: composer.workspace && composer.workspace !== "默认工作区" ? composer.workspace : undefined,
          skill: composer.skill || undefined,
          auto_skill: !composer.skill,
          // 本轮主脑。老 agent 不认识这个字段会直接忽略，且没选模型时 ops 后端
          // 会整个剔除它 —— 两个方向都安全。
          model: modelSwitchable && modelPick ? modelPick : undefined,
          reasoning_effort: reasoningEffort || undefined,
          plan_mode,
          approval,
          // 目标模式：达成之前不收尾。只在打开时下发 —— 关着的时候整个字段消失，
          // 老 agent 收到的 payload 与加这个开关之前逐字一致。
          goal_mode: (!plan_mode && composer.goal) || undefined,
          // 人设排最前：它定义"以什么身份、什么判断标准作答"，逻辑上先于本轮材料。
          system: [
            composer.system ? "[角色设定 —— 按这个身份和判断标准作答]\n" + composer.system : "",
            input.visionSystem,
            input.imageRefSystem,
            input.refSystem,
          ].filter(Boolean).join("\n\n") || undefined,
          // 附图走 attachments，agent 会把它并进**这一轮的 user 消息**（跟着历史和
          // 存档走）；塞在 system 里的话，system 每轮重建、落盘时被本轮那份覆盖，
          // 下一轮模型手里一个字都没有，只能否认自己看过图。
          attachments: input.attachments.length ? input.attachments : undefined,
          persist: true,
          inject_retrieval: true,
          // 要模型的思考流：活动行上"它在想什么"比"它在调哪个工具"更贴近现在发生了什么。
          stream_reasoning: true,
          stream_cards: true,
          // 这一端有人在看，也画得出选项卡 —— 模型拿不准时才该把岔路弹过来。
          interactive: true,
          ops_context: { board: "console", pathname: "/console" },
        },
        stream.handlers,
        { signal: ctrl.signal },
      );
    } catch (e: any) {
      stream.finish();
      if (ctrl.signal.aborted) {
        patchTurn(aiId, (t) => ({ running: false, text: t.text || "（已停止）" }));
        window.clearInterval(tick);
        setBusy(false);
        abortRef.current = null;
        return;
      }
      // serve 明说失败（模型报错/额度不足）不走这里：那是 error 事件，由 turnStream 的
      // onError 当场写进气泡。到这里的都是传输层的问题。
      if (liveSid) {
        // 传输断链，但 serve 端的轮次独立继续执行 —— 不重发（重发会把同一个多分钟的
        // agentic 轮次再跑一遍），**改为接回活轮日志**：断的只是这根管子，进度一条
        // 都没丢，重新接上就能继续看它跑。接不上（老 agent 没有这个端点）才退回轮询落盘的回答。
        const followed = await followLive(liveSid, aiId, ctrl.signal);
        if (!followed) {
          patchTurn(aiId, { text: "连接中断，但模型仍在后台继续，正在等待结果…" });
          const answer = await ivyeaAwaitSessionAnswer(liveSid, sentAt);
          if (answer) { recovered = answer; patchTurn(aiId, { text: answer }); }
          else patchTurn(aiId, { failed: true, text: "这轮时间较长，后台仍在处理；完成后可在会话历史里查看。" });
        }
      } else {
        // 连会话都没建起来、一个字也没出来：把原因和去处写清楚，不悄悄换别的模型顶替。
        const why = String(e?.message || "请求失败");
        patchTurn(aiId, { failed: true, running: false, text: /fetch|network|HTTP 50[234]/i.test(why)
          ? `这次未能确认智能体连接。请在[系统配置 → 全局智能体](/hub-settings#agents)检查当前智能体状态，并核对会话历史。\n\n（${why}）` : why });
      }
    } finally {
      stream.finish();         // 没落地的那一帧 + 最后一批思考，收尾时补进去
      window.clearInterval(tick);
      // 这一轮完了通知左栏再取一次：预览、时间要更新，而标题是服务端跑完这一轮才
      // 由模型起的（SessionRail 收到这条会延后再补取一次，正好接住它）。
      if (liveSid) notifyConsoleSessionsChanged(liveSid);
      patchTurn(aiId, (t) => ({
        running: false,
        elapsedMs: Date.now() - startedAt,
        // 收尾时刻只在这一轮**真的结束**时才记。按停止走的是 /chat/cancel，agent
        // 确认停住后这条流会正常收尾（照写）；而"停不掉、只好断流"那条兜底路径下
        // 轮次还在 agent 那边跑，那时候写一行"结束于 09:49"就是在撒谎。
        ...(ctrl.signal.aborted ? {} : { endedAt: Date.now() }),
        // 断链/取消的轮次也把测到的部分留下 —— 半截数据仍然能说明"卡在哪"。
        metrics: {
          ...(t.metrics || { startedAt }),
          firstTokenAt: stream.firstTokenAt() || undefined,
          lastTokenAt: stream.lastTokenAt() || undefined,
          usage: stream.usage() || t.metrics?.usage,
        },
      }));
      setBusy(false);
      abortRef.current = null;
    }

    notifyConsoleSessionsChanged();     // 新会话进左栏 / 已有会话更新时间
    const answered = recovered || stream.text();
    // 被用户停掉的轮次不跑跟进建议：那是**又一次模型调用**，而他刚说的是"别做了"。
    if (answered.trim() && !cancelledRef.current) void loadFollowUps(text, answered);
    cancelledRef.current = false;
    // images / docs / picked / modelPick 都必须在依赖里：send 里读了它们。漏掉的话这个回调会
    // 闭包住旧值 —— 贴完图不打字直接发，图就丢了；换了模型不打字直接发，还用旧模型。
  }, [composer, busy, sessionId, images, docs, picked, modelPick, modelSwitchable, reasoningEffort, agentTakesAttachments,
      patchTurn, notify, loadFollowUps, setFollowUps, makeTurnStream, followLive, setComposer, setImages, setDocs, setPicked,
      setTurns, setBusy, setSessionId, setUsage, abortRef, cancelledRef, onNewSessionId]);

  return { send, pendingTopRef };
}

/** 新一轮发出后，把那条问题滚到视野顶端（只做一次），之后照常跟随。 */
export function usePinNewQuestion(pendingTopRef: React.MutableRefObject<string>,
                                  bodyRef: React.RefObject<HTMLDivElement>, turns: Turn[],
                                  scrollTo: (top: number) => void, setFollow: (v: boolean) => void) {
  useEffect(() => {
    const id = pendingTopRef.current;
    if (!id) return;
    const el = bodyRef.current;
    const node = el?.querySelector(`[data-turn="${id}"]`) as HTMLElement | null;
    if (!el || !node) return;
    pendingTopRef.current = "";
    // 走 scrollTo 而不是直接写 scrollTop：直接写会被 scroll 监听当成"用户翻上去了"，
    // 跟随就此关掉，后面的回答一个字都不跟。
    scrollTo(node.offsetTop - el.offsetTop - 8);
    setFollow(true);              // 之后照常跟随，直到用户自己往上翻
  }, [turns, scrollTo, setFollow, pendingTopRef, bodyRef]);
}
