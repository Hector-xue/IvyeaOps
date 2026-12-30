import { useEffect, useState } from "react";
import { getMission, type Mission, type MissionSummary, type Progress } from "../../api/bots";
import { errText } from "../../lib/errText";
import { isActive, NEEDS_LABEL } from "./labels";

export function active(m: MissionSummary) {
  return Boolean(m.manager_busy || isActive(m.status) || m.running);
}
export function attention(m: MissionSummary) {
  return Boolean(m.needs || m.status === "needs_you" || m.status === "failed" || (m.manager_discussion && m.error));
}
export function matches(m: MissionSummary, query: string) {
  const haystack = [m.title, m.goal, m.workspace, m.id, m.now].join("\n").toLowerCase();
  return query.trim().toLowerCase().split(/\s+/).every(word => haystack.includes(word));
}

export function progressText(p: Progress) {
  return ["完成 " + p.done + "/" + p.total, p.failed && "失败 " + p.failed, p.skipped && "跳过 " + p.skipped].filter(Boolean).join(" · ");
}

// 切换或退出对照后丢弃迟到结果。慢连接一次只读一份，不因概览刷新反复取消读取。
export function usePreview(id: string, moving: boolean, updated: number) {
  const [data, setData] = useState<Mission | null>(null);
  const [failed, setFailed] = useState({ id: "", text: "" });
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!id) return;
    let alive = true;
    let pending = false;
    const read = async () => {
      if (pending || document.hidden) return;
      pending = true;
      try {
        const next = await getMission(id);
        if (next.id !== id) throw new Error("工作单编号不一致");
        if (alive) {
          setData(old => old?.id === id && (old.seq > next.seq || old.updated_at > next.updated_at) ? old : next);
          setFailed({ id: "", text: "" });
        }
      } catch (e) {
        if (alive) setFailed({ id, text: errText(e, "暂时读不到工作单") });
      } finally { pending = false; }
    };
    void read();
    document.addEventListener("visibilitychange", read);
    const timer = moving ? window.setInterval(read, 6000) : undefined;
    return () => {
      alive = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", read);
    };
  }, [id, moving, moving ? 0 : updated, retry]);
  return { data: data?.id === id ? data : null, error: failed.id === id ? failed.text : "", reload: () => setRetry(i => i + 1) };
}

export type Excerpt = { key: string; title: string; text: string; href: string };
export function excerpts(m: Mission) {
  const base = "/bots/" + encodeURIComponent(m.id);
  const result: Excerpt[] = [];
  function add(key: string, title: string, text?: string, href = base) {
    // 工作台不预加载远程图片或原单附件，不把隐藏的链接地址带入新讨论。
    const body = text?.replace(/!?\[([^\]\n]*)\]\([^\n)]*\)/g, "$1")
      .replace(/(?:https?:\/\/|\/|data:image\/)\S*?\.(?:png|jpe?g|gif|webp|svg|bmp|avif)(?:\?\S*)?(?=\s|$)|data:image\/\S+/gi, "（图片见原单）").trim();
    if (body) result.push({ key, title, text: body, href });
  }
  add("issue", "待处理", m.needs?.text || m.error);
  for (const c of m.cards) {
    const asks = m.live?.[c.id]?.asks;
    const text = asks?.map(a => a.title).join("\n") || c.needs?.text;
    if (text) add("need-" + c.id, NEEDS_LABEL[c.needs?.kind || ""] || "等你处理", text, base + "?card=" + encodeURIComponent(c.id));
  }
  add("report", m.report?.partial ? "阶段汇报" : "交付汇报", m.report?.text);
  const messages = m.manager?.messages || [];
  for (let i = messages.length - 1; i >= 0; --i) {
    const msg = messages[i];
    if (msg.role !== "user") add("turn-" + i,
      ({ manager: "总管答复", decision: "决策", research: "研究记录" })[msg.role] + " · " + (i + 1),
      msg.text, base + "?turn=" + i);
  }
  const proposal = m.manager?.proposal;
  if (proposal) add("proposal", "执行方案", [proposal.goal, proposal.scope, ...proposal.checks].filter(Boolean).join("\n"));
  const byTime = [...m.cards].sort((a,b) => b.updated_at - a.updated_at);
  for (const c of byTime) {
    const live = m.live?.[c.id];
    const link = base + "?card=" + encodeURIComponent(c.id);
    add("card-" + c.id, (c.summary ? "小结" : "进展") + " · " + c.title, c.summary || live?.text || c.partial || live?.step || c.last_step, link);
    const review = c.reviews[c.reviews.length - 1];
    if (review) add("review-" + c.id, "验收 · " + c.title,
      [review.reason, review.fix, ...review.checks.map(k => (k.ok ? "通过 " : "未通过 ") + k.criterion + " " + k.why)].filter(Boolean).join("\n"), link);
  }
  add("plan", "任务安排", [m.plan_note, ...m.cards.map(c => "· " + c.title)].filter(Boolean).join("\n"));
  add("goal", "最初目标", m.goal);
  return result;
}
