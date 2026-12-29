/**
 * 自动化首页（不选环节时右边那一栏）：现在要处理什么 → 接下来谁什么时候跑 → 跑得稳不稳 → 还有哪些没开。
 * 数据：GET /automation/digest（services/automation.digest + automation_insight，ADR-0077）。
 *
 * 以前一进来默认替你选中一个环节，各环节之间的事（今天一共要处理几件、明早几点谁会跑、哪个最近老挂）
 * 要一个个点开才拼得出来。
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getDigest, type Digest, type ReminderGroup } from "../../../api/automation";
import { Button, Notice, Skeleton } from "../../../components/ds";
import Icon from "../../../components/Icon";
import { errText } from "../../../lib/errText";
import RunBars from "./RunBars";

const WEEKDAY = "日一二三四五六";

function dayLabel(ts: number): string {
  const d = new Date(ts * 1000);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const diff = Math.round((new Date(d).setHours(0, 0, 0, 0) - today.getTime()) / 86400000);
  const base = `${d.getMonth() + 1}/${d.getDate()} 周${WEEKDAY[d.getDay()]}`;
  return diff === 0 ? `今天 · ${base}` : diff === 1 ? `明天 · ${base}` : base;
}

function stamp(ts: number): string {
  return ts ? new Date(ts * 1000).toLocaleDateString("zh-CN") : "";
}

type Props = {
  groups: ReminderGroup[];
  update: (keys: string[], ignored: boolean) => Promise<void>;
  open: (id: string) => void;
};

function Reminders({groups, update, open}: Props) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const save = async (keys: string[], ignored: boolean) => {
    setError(""); setSaving(true);
    try { await update(keys, ignored); }
    catch (e) { setError(errText(e, "未能保存提醒状态，请重试")); }
    finally { setSaving(false); }
  };
  const list = (ignored: boolean) => groups.map(g => {
    const rows = g.items.filter(r => r.ignored === ignored);
    if (!rows.length) return null;
    return <div key={g.step} className="ao-group">
      <div className="ao-group-hd">
        <button type="button" onClick={() => open(g.step)}>
          <strong>{g.name} · {rows.length} 条 ›</strong>
          <span>{[stamp(g.at), g.stopped ? "已停用 · 历史提醒" : "查看报告"].filter(Boolean).join(" · ")}</span>
        </button>
        {rows.length > 1 && <button type="button" className="ao-change" disabled={saving}
          onClick={() => void save(rows.map(r => r.key), !ignored)}>{ignored ? "整组恢复" : "整组忽略"}</button>}
      </div>
      <ul className="ao-todo">
        {rows.map(r => {
          const text = <>
            <i className={"ai-lv is-" + r.level}>{r.level === "high" ? "高" : "中"}</i>
            <span className="ao-todo-main">
              <b>{r.title}</b>
              {r.why && <span>{r.why}</span>}
              <span>{r.link ? stamp(r.at || 0) + " · 查看商品" : "查看报告"}{(r.streak || 0) > 1 ? ` · 连续 ${r.streak} 次` : ""}{r.actions ? " · 有处理建议" : ""} ›</span>
            </span>
          </>;
          return <li key={r.key}>
            {r.link ? <Link to={r.link}>{text}</Link> : <button type="button" onClick={() => open(g.step)}>{text}</button>}
            <button type="button" className="ao-change" disabled={saving} onClick={() => void save([r.key], !ignored)}>
              {ignored ? "恢复" : "忽略本次"}
            </button>
          </li>;
        })}
      </ul>
    </div>;
  });
  const all = groups.flatMap(g => g.items);
  const hidden = all.filter(r => r.ignored).length;
  return <section id="auto-reminders" className="ao-sec" tabIndex={-1}>
    <h3 aria-live="polite">待处理提醒<em>{all.length - hidden}</em></h3>
    {error && <Notice tone="bad">{error}</Notice>}
    {all.length === hidden && <p className="ao-empty">暂无待处理提醒</p>}
    {list(false)}
    {!!hidden && <details className="ao-hidden"><summary>已忽略 {hidden} 条 · 查看或恢复</summary>{list(true)}</details>}
    {!!all.length && <p className="ao-help">忽略只对你这一次生效。原报告和后续提醒会保留。</p>}
  </section>;
}

function hm(ts: number): string {
  const d = new Date(ts * 1000);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export default function Overview({ open, refreshKey, onBack, groups, update }: Props & {refreshKey: number; onBack: () => void}) {
  return <div className="auto-pane ao">
    <header className="auto-pane-hd">
      <button type="button" className="auto-back" onClick={onBack} aria-label="返回清单"><Icon name="chev-down" size={16} /></button>
      <div className="auto-pane-t"><h2>总览</h2></div>
    </header>
    <Reminders open={open} groups={groups} update={update}/>
    <ScheduleSummary open={open} refreshKey={refreshKey}/>
  </div>;
}

function ScheduleSummary({open, refreshKey}: {open: (step: string) => void; refreshKey: number}) {
  const [d, setD] = useState<Digest | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    getDigest().then((x) => { if (alive) { setD(x); setErr(""); } })
      .catch((e) => { if (alive) setErr(errText(e, "读不到自动化总览")); });
    return () => { alive = false; };
  }, [refreshKey]);

  if (err && !d) return <div className="auto-pane"><Notice tone="bad">{err}</Notice></div>;
  if (!d) return <div className="auto-pane"><Skeleton rows={7} height={20} /></div>;

  const days: [string, Digest["upcoming"]][] = [];
  for (const u of d.upcoming) {
    const k = dayLabel(u.at);
    const last = days[days.length - 1];
    if (last && last[0] === k) last[1].push(u); else days.push([k, [u]]);
  }
  return (
    <>
      <div className="ao-grid">
        <section className="ao-sec">
          <h3>接下来一周</h3>
          {days.length === 0 && !d.continuous.length ? (
            <p className="ao-empty">还没有启用定时的环节。在左边选一个，先试跑一次看看有没有用。</p>
          ) : (
            <div className="ao-cal">
              {days.map(([k, rows]) => (
                <div key={k} className="ao-day">
                  <span className="ao-day-k">{k}</span>
                  <ul>{rows.map((u, i) => (
                    <li key={i}><button type="button" onClick={() => open(u.step)}><time>{hm(u.at)}</time>{u.name}</button></li>
                  ))}</ul>
                </div>
              ))}
              {d.continuous.length > 0 && (
                <div className="ao-day">
                  <span className="ao-day-k">一直在跑</span>
                  <ul>{d.continuous.map((c) => (
                    <li key={c.step}><button type="button" onClick={() => open(c.step)}><time>{c.when}</time>{c.name}</button></li>
                  ))}</ul>
                </div>
              )}
            </div>
          )}
        </section>

        <section className="ao-sec">
          <h3>跑得稳不稳</h3>
          {d.health.length === 0 ? <p className="ao-empty">启用的环节跑过几次之后，这里看得出谁最近老失败、谁越跑越慢。</p> : (
            <ul className="ao-health">
              {d.health.map((h) => (
                <li key={h.step}>
                  <button type="button" onClick={() => open(h.step)}>
                    <span className="ao-h-name"><b>{h.name}</b>
                      <span className={h.fail_streak >= 2 ? "is-bad" : ""}>
                        {h.fail_streak >= 2 ? `连着 ${h.fail_streak} 次没跑成`
                          : h.success_rate === null ? "还没跑完过" : `成功 ${Math.round(h.success_rate * 100)}% · ${h.runs} 次`}
                        {h.avg_seconds ? ` · 平均 ${h.avg_seconds < 90 ? `${h.avg_seconds} 秒` : `${Math.round(h.avg_seconds / 60)} 分钟`}` : ""}
                      </span>
                    </span>
                    <RunBars points={h.trend} height={20} bar={5} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {d.idle.length > 0 && (
        <section className="ao-sec">
          <h3>还没开的<em>{d.idle.length}</em></h3>
          <ul className="ao-idle">
            {d.idle.map((x) => (
              <li key={x.step}>
                <b>{x.name}</b>
                <p>{x.desc}</p>
                {x.blocked
                  ? <span className="ao-idle-why">{x.blocked}才能用</span>
                  : <Button size="sm" onClick={() => open(x.step)}>看看 / 试跑</Button>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
