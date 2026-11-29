import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  INBOX_CHANGED_EVENT, fetchInbox, markInboxAllRead, markInboxRead,
  type InboxItem, type InboxKind, type InboxResult,
} from "../../api/insights";
import { errText } from "../../lib/errText";
import { Chips, fmtWhen } from "../../components/insights/ui";

/**
 * 收件箱：需要你看一眼的事都在这儿。
 *
 * 审批、工单、连接失败是「必须处理」的 —— 处理掉才会消失，标已读不算；
 * 异动和定时任务结果是「看过就行」的 —— 点开或「全部已读」即可。
 */

type Filter = "all" | "todo" | InboxKind;

const KIND_ZH: Record<InboxKind, string> = {
  approval: "审批", ticket: "工单", connection: "连接", alert: "异动", schedule: "定时任务",
};

function announce() {
  window.dispatchEvent(new CustomEvent(INBOX_CHANGED_EVENT));
}

export default function Inbox() {
  const [data, setData] = useState<InboxResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const navigate = useNavigate();
  const seq = useRef(0);

  const load = useCallback(async () => {
    const my = ++seq.current;
    setErr("");
    try {
      const d = await fetchInbox();
      if (my === seq.current) setData(d);
    } catch (e) {
      if (my === seq.current) setErr(errText(e, "读取收件箱失败"));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void load(); }, 60000);
    return () => window.clearInterval(t);
  }, [load]);

  const items = useMemo(() => (data?.items || []).filter((it) =>
    filter === "all" ? true : filter === "todo" ? !!it.sticky : it.kind === filter), [data, filter]);

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const it of data?.items || []) if (!it.read) c[it.kind] = (c[it.kind] || 0) + 1;
    return c;
  }, [data]);
  const todo = (data?.items || []).filter((it) => it.sticky).length;

  const open = async (it: InboxItem) => {
    if (!it.read && !it.sticky) {
      // 乐观更新：先在界面上标已读，请求失败也不回滚 —— 最坏是下次刷新再出现一次。
      setData((d) => d && { ...d, unread: Math.max(0, d.unread - 1),
        items: d.items.map((x) => (x.id === it.id ? { ...x, read: true } : x)) });
      markInboxRead([it.id]).then(announce).catch(() => undefined);
    }
    navigate(it.link);
  };

  const readAll = async () => {
    try {
      await markInboxAllRead();
      announce();
      await load();
    } catch (e) {
      setErr(errText(e, "操作失败"));
    }
  };

  const hasReadable = (data?.items || []).some((it) => !it.read && !it.sticky);

  return (
    <div className="ib-page">
      <div className="ptitle ib-title">
        收件箱
        <span className="ptitle-count">{data ? data.unread || "" : ""}</span>
        {hasReadable && <button className="ov-link-btn ib-readall" onClick={() => void readAll()}>全部已读</button>}
      </div>

      <Chips<Filter> value={filter} onChange={setFilter} options={[
        { value: "all", label: "全部" },
        { value: "todo", label: "要处理", count: todo || undefined },
        { value: "alert", label: "异动", count: counts.alert },
        { value: "schedule", label: "定时任务", count: counts.schedule },
      ]} />

      {err && <div className="ov-error">{err}</div>}

      {loading && !data ? (
        <div className="ov-skel">{[0, 1, 2].map((i) => <div key={i} className="skeleton line lg" />)}</div>
      ) : items.length === 0 ? (
        <div className="ov-empty ib-empty">
          {filter === "all" ? "没有新消息。Agent 停下来等你确认、领星工单、ASIN 异动和定时任务的结果都会出现在这里。" : "这一类没有消息。"}
        </div>
      ) : (
        <ul className="ib-list">
          {items.map((it) => (
            <li key={it.id}>
              <button className={"ib-item " + it.level + (it.read ? " read" : "")} onClick={() => void open(it)}>
                <span className="ib-dot" aria-hidden />
                <span className="ib-main">
                  <span className="ib-row">
                    <span className="ib-kind">{KIND_ZH[it.kind]}</span>
                    <span className="ib-item-title">{it.title}</span>
                  </span>
                  {it.body && <span className="ib-body">{it.body}</span>}
                </span>
                <span className="ib-when">{fmtWhen(it.ts)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {data && Object.keys(data.errors).length > 0 && (
        <div className="ov-muted">有几类消息这次没读到：{Object.keys(data.errors).join("、")}。</div>
      )}
    </div>
  );
}
