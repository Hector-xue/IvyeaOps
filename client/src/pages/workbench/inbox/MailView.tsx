import { useCallback, useEffect, useState } from "react";
import { draftMail, getMail, patchMail, sendMail, type MailDetail } from "../../../api/mail";
import { errText } from "../../../lib/errText";
import { Button, Card, MetaItem, Notice, PageHeader, Pill, Skeleton } from "../../../components/ds";

function when(ts: number): string {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
}

/** 「还剩 5 小时」/「已超过 24 小时」。亚马逊考核买家消息 24 小时内回复。 */
function due(deadline: number): { text: string; tone: "good" | "warn" | "bad" } {
  const left = deadline - Date.now() / 1000;
  if (left <= 0) return { text: "已超过 24 小时", tone: "bad" };
  const h = Math.floor(left / 3600);
  return { text: h ? `还剩 ${h} 小时回复` : "不到 1 小时", tone: left < 6 * 3600 ? "warn" : "good" };
}

/**
 * 一封买家来信：原话、AI 草稿（可改）、发送。
 *
 * 发送是这个功能唯一会对外产生影响的动作，所以：按钮在最后、要二次确认、
 * 确认框里写明「以哪个邮箱、发给谁、发出后不能撤回」。
 */
export default function MailView({ id, onBack, onChanged }: {
  id: string; onBack: () => void; onChanged: () => void;
}) {
  const [m, setM] = useState<MailDetail | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const [showRaw, setShowRaw] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await getMail(id);
      setM(d);
      setText(d.draft || "");
    } catch (e) { setErr(errText(e, "读不到这封邮件")); }
  }, [id]);
  useEffect(() => { void load(); }, [load]);

  const run = async (name: string, fn: () => Promise<MailDetail | void>) => {
    setBusy(name); setErr("");
    try {
      const d = await fn();
      if (d) { setM(d); setText(d.draft || ""); }
      onChanged();
    } catch (e) { setErr(errText(e, "操作失败")); }
    finally { setBusy(""); }
  };

  if (!m) {
    return (
      <div className="ib-page dsx-enter">
        <PageHeader title="买家来信" actions={<Button icon="chev-up" onClick={onBack}>返回收件箱</Button>} />
        {err ? <Notice tone="bad">{err}</Notice> : <Card><Skeleton rows={5} /></Card>}
      </div>
    );
  }

  const buyer = m.kind === "buyer";
  const d = buyer ? due(m.deadline) : null;
  const closed = m.status === "replied" || m.status === "ignored" || m.status === "done";

  const send = () => {
    const to = m.reply_to || m.from_addr;
    if (!window.confirm(`发给买家（经亚马逊转发到 ${to}）？\n发出后不能撤回。`)) return;
    void run("send", () => sendMail(m.id, text));
  };

  return (
    <div className="ib-page dsx-enter mlx">
      <PageHeader title={buyer ? "买家来信" : "亚马逊通知"}
        meta={<>
          {m.category && <MetaItem>{m.category}</MetaItem>}
          {d && !closed && <MetaItem tone={d.tone}>{d.text}</MetaItem>}
          {m.status === "replied" && <MetaItem tone="good">已回复</MetaItem>}
          {m.status === "ignored" && <MetaItem>已忽略</MetaItem>}
        </>}
        actions={<Button onClick={onBack}>返回收件箱</Button>} />

      {err && <Notice tone="bad">{err}</Notice>}

      <Card title={m.subject || "（无标题）"}
        desc={[m.from_name || m.from_addr, m.order_id && `订单 ${m.order_id}`, when(m.received_at)].filter(Boolean).join(" · ")}>
        <div className="mlx-meta">
          {m.urgency === "high" && <Pill tone="bad">紧急</Pill>}
          {m.summary && <span className="mlx-sum">{m.summary}</span>}
          {m.classified_by === "rule" && <span className="mlx-by">按关键词分类（模型没回话）</span>}
        </div>
        <div className="mlx-text">{(buyer ? m.buyer_text : m.body) || m.body}</div>
        {buyer && m.buyer_text !== m.body && (
          <button type="button" className="mlx-raw-btn" onClick={() => setShowRaw((v) => !v)}>
            {showRaw ? "收起原始邮件" : "看原始邮件"}
          </button>
        )}
        {showRaw && <pre className="mlx-raw">{m.body}</pre>}
        {!buyer && m.status === "notice" && (
          <div className="mlx-actions">
            <Button kind="primary" disabled={!!busy} onClick={() => run("done", () => patchMail(m.id, { status: "done" }))}>
              已处理
            </Button>
          </div>
        )}
      </Card>

      {buyer && (
        <Card title="回复" desc={m.status === "replied"
          ? `已于 ${when(m.replied_at)} 发出${m.replied_by ? `（${m.replied_by}）` : ""}`
          : "AI 起草，你改好再发。不要放链接、不要求好评、不引导站外交易。"}>
          {m.status === "replied" ? (
            <div className="mlx-text">{m.draft}</div>
          ) : (
            <>
              <textarea className="mlx-draft" value={text} onChange={(e) => setText(e.target.value)}
                placeholder={busy === "draft" ? "正在起草…" : "点「生成草稿」让 AI 先写一版，或者直接在这里写"}
                rows={10} disabled={busy === "draft" || m.status === "ignored"} />
              <div className="mlx-actions">
                <Button disabled={!!busy || m.status === "ignored"} onClick={() => run("draft", () => draftMail(m.id))}>
                  {busy === "draft" ? "起草中…" : text ? "重新生成" : "生成草稿"}
                </Button>
                <Button disabled={!!busy || text === (m.draft || "")} onClick={() => run("save", () => patchMail(m.id, { draft: text }))}>
                  保存草稿
                </Button>
                {m.status !== "ignored" ? (
                  <Button kind="ghost" disabled={!!busy} onClick={() => run("ignore", () => patchMail(m.id, { status: "ignored" }))}>
                    不用回
                  </Button>
                ) : (
                  <Button kind="ghost" disabled={!!busy} onClick={() => run("reopen", () => patchMail(m.id, { status: "classified" }))}>
                    重新打开
                  </Button>
                )}
                <span className="mlx-spacer" />
                <Button kind="primary" icon="send" disabled={!!busy || !text.trim() || m.status === "ignored"} onClick={send}>
                  {busy === "send" ? "发送中…" : "发送"}
                </Button>
              </div>
            </>
          )}
        </Card>
      )}
    </div>
  );
}
