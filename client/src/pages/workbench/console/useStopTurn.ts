/**
 * 真·停止。从 Console.tsx 拆出（2026-12-09 解耦复查）。
 *
 * 此前这里只有一行 `abortRef.current?.abort()` —— 那不是停止，是"我不看了"：
 * 轮次在 agent 那边照跑照烧 token（用户原话："有的任务不想做了却无法终止，
 * 难道要一直烧 token 吗"）。现在先让 agent 真停下来，再收尾。
 *
 * 三条路都必须说实话：
 *   · 停住了 → 等 agent 的 `cancelled` 事件把这一轮收尾（正文和落盘都在里面）；
 *   · 这条会话本来就没在跑（刚好收尾了）→ 断流即可，别显示"已停止"；
 *   · 停不掉（老 agent 没这个端点 / agent 挂了）→ 明说后台可能还在跑，
 *     绝不能让界面显示"已停止"而它其实还在花钱。
 */
import { useCallback, useRef, useState } from "react";
import { ivyeaChatCancel } from "../../../api/ivyeaAgent";
import { errText } from "../../../lib/errText";
import type { Notify } from "./useConsoleCatalog";
import type { ConsoleSession } from "./useSessionState";

export function useStopTurn(session: ConsoleSession, clearQueue: () => number, notify: Notify) {
  const { sessionId, abortRef } = session;
  // 正在请求 agent 停这一轮（按钮转成"正在停止…"，防连点）。
  const [stopping, setStopping] = useState(false);
  const stoppingRef = useRef(false);

  const stop = useCallback(async () => {
    if (stoppingRef.current) return;             // 连点两下不该发两次
    const sid = sessionId;
    if (!sid) {
      abortRef.current?.abort();                 // 会话还没建起来，只能断流
      return;
    }
    stoppingRef.current = true;
    setStopping(true);
    try {
      const out = await ivyeaChatCancel({ session_id: sid });
      if (out?.cancelled) {
        // 排着的追加指令一并作废：任务都不想做了，那几句话更不该自己跑起来。
        const dropped = clearQueue();
        notify("info", dropped
          ? `已停止这一轮，${dropped} 条待发的追加指令也一并取消。已经跑出来的内容都留着。`
          : "已停止这一轮。已经跑出来的内容都留着。");
        // 不立刻 abort：`cancelled` 事件里带着这一轮的正文，而且 agent 要在那之前
        // 把执行过程和时间账落盘。给它 6 秒，超时再断流兜底。
        //
        // **只掐这一轮那个 controller**，不是"6 秒后 abort 当时的 abortRef" ——
        // 用户停完马上又发了一句的话，那个引用早换成新一轮的了，会把刚发的这轮掐掉。
        const stoppingCtrl = abortRef.current;
        window.setTimeout(() => stoppingCtrl?.abort(), 6000);
      } else {
        abortRef.current?.abort();
        notify("info", "这一轮刚好已经结束了。");
      }
    } catch (e: any) {
      abortRef.current?.abort();
      notify("warn", errText(e, "没能停掉这一轮（agent 版本过旧或没连上）：已停止查看，但后台可能还在跑"));
    } finally {
      stoppingRef.current = false;
      setStopping(false);
    }
  }, [sessionId, abortRef, clearQueue, notify]);

  return { stop, stopping };
}
