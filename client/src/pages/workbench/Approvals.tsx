/**
 * 待审批 —— 手机上就能点同意/拒绝的那一页。
 *
 * 这一页是这个产品对 WorkBuddy「IM 远程下指令」的回答，而且是更安全的版本：
 * **只审批、不下达**。人不在电脑前时，能做的仅仅是对已经排到面前的操作说同意或
 * 拒绝，没法从手机上凭空发起一个新指令 —— 少了一整类"手滑把生产改了"的可能。
 *
 * 为什么要单独一页
 * ----------------
 * 审批此前只能按会话查：要处理一条，得先知道它在哪个会话、点进去、再在长长的
 * 对话里找到那张卡片。在电脑前还能忍，在手机上等于做不到。
 *
 * 决定走的是**和桌面端完全同一个接口**（`ivyeaChatPermission`）——那条路上有
 * 归属校验、有"另一个页签已经点过"的 409、有"agent 确认收下才留痕"。
 * 另起一条并行路径迟早会和它分叉，而分叉的代价是一条本该被拒的操作被放行。
 */
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ivyeaChatPermission,
  ivyeaPendingApprovals,
  type PendingApproval,
} from "../../api/ivyeaAgent";
import { listMail, type MailRow } from "../../api/mail";
import { errText } from "../../lib/errText";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill } from "../../components/ds";

function ago(ts: number): string {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return `${s} 秒前`;
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

export default function Approvals() {
  const navigate = useNavigate();
  const [items, setItems] = useState<PendingApproval[] | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [done, setDone] = useState<Record<string, string>>({});
  // 买家来信：草稿写好了、等人点「发送」的。发送本身在收件箱里做（要看原话、能改草稿），
  // 这里只把它们列出来 —— 「等你点头」的事都该在这一页看得到。没有买家来信权限就是空的。
  const [drafts, setDrafts] = useState<MailRow[]>([]);

  const load = useCallback(async () => {
    try {
      setItems(await ivyeaPendingApprovals());
      setErr("");
    } catch (e) {
      setErr(errText(e, "读不到待审批列表"));
    }
    listMail({ status: "drafted", kind: "buyer", limit: 50 }).then(setDrafts).catch(() => setDrafts([]));
  }, []);

  useEffect(() => {
    void load();
    // agent 那一步是**阻塞等待**的，还带超时。这里刷得勤一点，免得用户看着一条
    // 早已超时失效的卡片纠结要不要点。
    const t = window.setInterval(load, 15_000);
    return () => window.clearInterval(t);
  }, [load]);

  const decide = async (a: PendingApproval, choice: "approve" | "deny") => {
    setBusy(a.request_id);
    try {
      await ivyeaChatPermission({
        request_id: a.request_id, session_id: a.session_id, choice,
      });
      setDone((d) => ({ ...d, [a.request_id]: choice }));
      await load();
    } catch (e) {
      // 409 = 另一个页签已经点过 / 已超时。这不是错误，是"你来晚了"，
      // 说清楚比红一片有用。
      setDone((d) => ({ ...d, [a.request_id]: "gone" }));
      setErr(errText(e, "这条审批已经失效"));
      await load();
    } finally { setBusy(""); }
  };

  const list = items || [];

  return (
    <div className="ap-wrap dsx-enter">
      <PageHeader title="待审批"
        meta={items !== null && <MetaItem tone={list.length + drafts.length ? "warn" : "good"}>{list.length + drafts.length ? `${list.length + drafts.length} 个操作在等你点头` : "没有等你确认的操作"}</MetaItem>} />

      {err && <Notice tone="warn">{err}</Notice>}

      {items !== null && list.length === 0 && drafts.length === 0 && (
        <Card>
          <EmptyState icon="approval" title="没有等你确认的操作"
            desc="Agent 要改投放、写文件或跑命令时，会先停在这里等你点头。手机上也能处理。" />
        </Card>
      )}

      {drafts.length > 0 && (
        <div className="apx-list">
          {drafts.map((m) => (
            <article className="dsx-card apx-card" key={m.id}>
              <div className="apx-top">
                <Pill tone="warn" dot>买家来信 · 回复待发送</Pill>
                <span className="apx-time">{ago(m.drafted_at || m.received_at)}</span>
              </div>
              <div className="apx-title">{m.summary || m.subject}{m.order_id ? `（订单 ${m.order_id}）` : ""}</div>
              <div className="apx-actions">
                <Button kind="primary" onClick={() => navigate(`/inbox?mail=${encodeURIComponent(m.id)}`)}>
                  看草稿并发送
                </Button>
              </div>
            </article>
          ))}
        </div>
      )}

      <div className="apx-list">
        {list.map((a) => {
          const state = done[a.request_id];
          return (
            <article className={"dsx-card apx-card" + (state ? " done" : "")} key={a.request_id}>
              <div className="apx-top">
                <Pill tone="warn" dot>{a.op_type || "操作"}</Pill>
                <span className="apx-time">{ago(a.requested_at)}</span>
              </div>
              <div className="apx-title">{a.title || "（这一步没有给出说明）"}</div>

              {state ? (
                <div className="apx-state">
                  <Pill tone={state === "approve" ? "good" : state === "deny" ? "neutral" : "warn"}>
                    {state === "approve" ? "已同意" : state === "deny" ? "已拒绝" : "已失效"}
                  </Pill>
                </div>
              ) : (
                <div className="apx-actions">
                  {/* 拒绝放左边、同意放右边，且同意不是默认焦点 —— 这一页是在
                      手机上单手操作的，误触的代价是放行一个本该被拦的操作。 */}
                  <Button disabled={!!busy} onClick={() => decide(a, "deny")}>拒绝</Button>
                  <Button kind="primary" disabled={!!busy} onClick={() => decide(a, "approve")}>
                    {busy === a.request_id ? "提交中…" : "同意"}
                  </Button>
                </div>
              )}

              {/* 带上会话 id —— 光跳 /console 落地的是空白新任务，等于什么上下文也没看到。
                  任务台认地址栏的 ?session=，和左栏点开一条历史会话走同一条路。 */}
              <button className="apx-link"
                      onClick={() => navigate(a.session_id
                        ? `/console?session=${encodeURIComponent(a.session_id)}`
                        : "/console")}>
                去看完整上下文 →
              </button>
            </article>
          );
        })}
      </div>
    </div>
  );
}
