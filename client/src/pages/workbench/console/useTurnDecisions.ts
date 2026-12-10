/**
 * 轮次里等人拿主意的两样东西：审批卡（这一步许不许做）和选项卡（模型拿不准时弹的岔路）。
 * 从 Console.tsx 拆出（2026-12-09 解耦复查）。
 */
import { useCallback } from "react";
import {
  ivyeaChatPermission,
  ivyeaChatQuestion,
  type IvyeaPermissionRequest,
  type IvyeaQuestionRequest,
} from "../../../api/ivyeaAgent";
import { errText } from "../../../lib/errText";
import { withApprovalDecision } from "./derive";
import type { Notify } from "./useConsoleCatalog";
import type { ConsoleSession } from "./useSessionState";

export function useTurnDecisions(session: ConsoleSession, notify: Notify) {
  const { patchTurn, sessionId, setRailApprovals } = session;

  const decide = useCallback(async (turnId: string, req: IvyeaPermissionRequest, choice: string) => {
    // 先乐观落地，避免用户以为没点上；失败再回退成未决。
    patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, choice));
    try {
      await ivyeaChatPermission({ request_id: req.request_id, session_id: req.session_id || sessionId, choice });
      setRailApprovals((prev) => [...prev, { title: req.title || req.op_type, decision: choice, at: Date.now() }]);
    } catch (e: any) {
      const status = e?.response?.status;
      // 409 = 这条已经被处理过了（多半是另一个页签点的）。**不能退回"未决"** ——
      // 那一步确实已经执行/拒绝了，把卡片变回可点只会让人再点一次、再撞一次 409。
      if (status === 409) {
        setRailApprovals((prev) => [...prev, { title: req.title || req.op_type, decision: choice, at: Date.now() }]);
        notify("info", errText(e, "这条审批已经被处理过了"));
        return;
      }
      // 404 = 已超时失效或 ops 重启丢了登记。同样不该退回未决 —— 它永远不会成功了。
      if (status === 404) {
        patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, "abort"));
        notify("error", "这条审批已失效（超时或服务重启），那一步没有执行。");
        return;
      }
      patchTurn(turnId, (t) => withApprovalDecision(t, req.request_id, undefined));
      notify("error", errText(e, "提交审批失败，请重试"));
    }
  }, [patchTurn, sessionId, notify, setRailApprovals]);

  /** 回答一张选项卡。答不上去（超时/已被别的页签答了）就照实说，别装作点成功了。 */
  const answerQuestion = useCallback(async (
    turnId: string, req: IvyeaQuestionRequest, answers: Record<string, string>,
  ) => {
    try {
      // session_id 是**归属凭据**，不是可选的补充信息：ops 按"这条会话是不是你的"
      // 放行（那份归属落在库里，ops 重启还在）。req.session_id 是 agent 发卡时带的，
      // 优先用它 —— 页面上的 sessionId 在极少数时序下还没落定。
      await ivyeaChatQuestion({ request_id: req.request_id, session_id: req.session_id || sessionId, answers });
      patchTurn(turnId, (t) => ({
        questions: (t.questions || []).map((q) =>
          q.req.request_id === req.request_id ? { ...q, answers } : q),
      }));
    } catch (e: any) {
      notify("warn", errText(e, "这张选项卡已经失效（多半是超时后按推荐项继续了）"));
      patchTurn(turnId, (t) => ({
        questions: (t.questions || []).map((q) =>
          q.req.request_id === req.request_id ? { ...q, auto: true } : q),
      }));
    }
  }, [sessionId, notify, patchTurn]);

  return { decide, answerQuestion };
}
