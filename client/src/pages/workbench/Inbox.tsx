import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import FieldSelect from "../../components/ds/FieldSelect";
import MailView from "./inbox/MailView";
import {
  INBOX_CHANGED_EVENT, fetchInbox, markInboxAllRead, markInboxRead,
  type InboxItem, type InboxKind, type InboxResult,
} from "../../api/insights";
import { errText } from "../../lib/errText";
import { fmtWhen } from "../../components/insights/ui";
import Icon from "../../components/Icon";
import { Button, Card, EmptyState, MetaItem, Notice, PageHeader, Pill, Segmented, Skeleton } from "../../components/ds";

/**
 * 收件箱：需要你看一眼的事都在这儿。
 *
 * 审批、工单、连接失败是「必须处理」的 —— 处理掉才会消失，标已读不算；
 * 异动和定时任务结果是「看过就行」的 —— 点开或「全部已读」即可。
 */

type Filter = "all" | "todo" | InboxKind;

const KIND_ZH: Record<InboxKind, string> = {
  desk_confirm: "电脑节点", approval: "审批", ticket: "工单", connection: "连接", alert: "异动", schedule: "定时任务", mail: "买家来信", quota: "AI 额度", bot: "Bot",
};
const KIND_ICON: Record<InboxKind, string> = {
  desk_confirm: "approval", approval: "approval", ticket: "todo", connection: "lingxing", alert: "bell", schedule: "schedule", mail: "mail", quota: "gauge", bot: "bots",
};

/** 看起来像机器原文的报错：HTTP 状态行、JSON、Python 异常。 */
const RAW_ERR = /^(HTTP \d{3}\b|\{|\[|Traceback|[A-Z][A-Za-z]+Error\b)/;

function announce() {
  window.dispatchEvent(new CustomEvent(INBOX_CHANGED_EVENT));
}

/**
 * 摘要是后端用「 · 」拼好的一串。时限和进度那几段单独上色：
 * 「已超过 24 小时」「不到 1 小时」红，6 小时以内橙；「草稿已写好」绿。整句一样灰时看不出哪封急。
 */
function bodyParts(body: string) {
  const parts = body.split(" · ");
  if (parts.length < 2 && !/还剩|已超过|不到 1 小时|草稿已写好/.test(body)) return body;
  const tone = (p: string) => {
    if (/已超过|不到 1 小时/.test(p)) return "bad";
    const h = /还剩 (\d+) 小时/.exec(p);
    if (h) return Number(h[1]) <= 6 ? "warn" : "";
    if (/草稿已写好/.test(p)) return "good";
    return "";
  };
  return parts.map((p, i) => (
    <span key={i}>{i > 0 && " · "}{tone(p) ? <b className={"ibx-tone " + tone(p)}>{p}</b> : p}</span>
  ));
}

export default function Inbox() {
  const [data, setData] = useState<InboxResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const navigate = useNavigate();
  const seq = useRef(0);
  // ?mail=<id>：买家来信在收件箱里就地打开（看原话、改草稿、发送），不另开一个板块。
  const [params, setParams] = useSearchParams();
  // ?filter=mail：自动化页「买家来信」环节的「去看」直接落到这一类
  const [filter, setFilter] = useState<Filter>(() => (params.get("filter") as Filter) || "all");
  const mailId = params.get("mail") || "";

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

  const sticky = items.filter((it) => it.sticky);
  const rest = items.filter((it) => !it.sticky);
  const row = (it: InboxItem) => (
    <li key={it.id}>
      <button className={"ibx-item " + it.level + (it.read ? " read" : "") + (it.sticky ? " sticky" : "")} onClick={() => void open(it)}>
        <span className={"ibx-ic " + it.kind}><Icon name={KIND_ICON[it.kind]} size={16} /></span>
        <span className="ibx-main">
          <span className="ibx-top">
            {!it.read && !it.sticky && <i className="ibx-unread" aria-label="未读" />}
            <span className="ibx-title">{it.title}</span>
            {it.level === "crit" && <Pill tone="bad">紧急</Pill>}
          </span>
          {it.body && (RAW_ERR.test(it.body)
            // 原始报错（HTTP 400: {"error":…}）：一行等宽浅色，悬停看全文 —— 不让一串 JSON 抢标题的戏
            ? <span className="ibx-body rf-err-line" title={it.body}>{it.body}</span>
            : <span className="ibx-body">{bodyParts(it.body)}</span>)}
        </span>
        <span className="ibx-side">
          <span className="ibx-when dsx-num">{fmtWhen(it.ts)}</span>
          <span className="ibx-kind">{KIND_ZH[it.kind]}</span>
        </span>
        <Icon name="chev-down" size={14} className="ibx-chev" />
      </button>
    </li>
  );

  if (mailId) {
    return (
      <MailView id={mailId}
        onBack={() => { params.delete("mail"); setParams(params, { replace: true }); void load(); }}
        onChanged={() => { announce(); void load(); }} />
    );
  }

  const filters: { value: Filter; label: string; count?: number }[] = [
    { value: "all", label: "全部" },
    { value: "todo", label: "要处理", count: todo || undefined },
    ...(counts.mail || (data?.items || []).some((it) => it.kind === "mail")
      ? [{ value: "mail" as Filter, label: "买家来信", count: counts.mail }] : []),
    { value: "alert", label: "异动", count: counts.alert },
    { value: "schedule", label: "定时任务", count: counts.schedule },
    ...((data?.items || []).some((it) => it.kind === "quota")
      ? [{ value: "quota" as Filter, label: "AI 额度", count: counts.quota }] : []),
  ];
  return (
    <div className="ib-page dsx-enter">
      <PageHeader<Filter>
        title="收件箱"
        meta={data && <>
          <MetaItem tone={todo ? "warn" : "good"}>{todo ? `${todo} 件要处理` : "没有要处理的"}</MetaItem>
          {data.unread > 0 && <MetaItem>{data.unread} 条未读</MetaItem>}
        </>}
        actions={hasReadable && <Button icon="step-ok" onClick={() => void readAll()}>全部已读</Button>}
        toolbar={
          <>
            <Segmented<Filter> value={filter} onChange={setFilter} options={filters} />
            <FieldSelect title="消息筛选" value={filter} onChange={v => setFilter(v as Filter)}
              options={filters.map(({value,label,count}) => ({value,label:count ? label + " · " + count : label}))} />
          </>
        }
      />

      {err && <Notice tone="bad">{err}</Notice>}

      {loading && !data ? <Card><Skeleton rows={4} height={20} /></Card> : items.length === 0 ? (
        <Card>
          <EmptyState icon="bell" title={filter === "all" ? "收件箱是空的" : "这一类没有消息"}
            desc={filter === "all" ? "Agent 停下来等你确认、领星工单、买家来信、ASIN 异动和定时任务的结果，都会出现在这里。" : undefined} />
        </Card>
      ) : (
        <div className="dsx-stack">
          {sticky.length > 0 && (
            <Card flush title="需要你处理" desc="处理掉才会消失，标已读不算">
              <ul className="ibx-list">{sticky.map(row)}</ul>
            </Card>
          )}
          {rest.length > 0 && (
            <Card flush title={sticky.length > 0 ? "其他消息" : "消息"} desc="看过就行，点开即标为已读">
              <ul className="ibx-list">{rest.map(row)}</ul>
            </Card>
          )}
        </div>
      )}

      {data && Object.keys(data.errors).length > 0 && (
        <Notice tone="neutral">有几类消息这次没读到：{Object.keys(data.errors).join("、")}。</Notice>
      )}
    </div>
  );
}
