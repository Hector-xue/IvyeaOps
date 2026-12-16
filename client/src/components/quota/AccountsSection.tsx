/**
 * 服务器监控 → AI 额度 → 「<某家命令行> 账号」：存了哪些订阅账号、各自还剩多少，一键切换。
 * 不认是哪一家：有哪几家、叫什么都来自后端 services/cli_accounts 的登记表。
 *
 * 切换只换「当前生效的登录」，对话历史、记忆、项目都不动：正在跑的会话下一条消息起就用新账号。
 * 数据全由后端 services/cli_accounts 经官方命令行读；这里只读缓存 + 动作。只给管理员（接口 403 时整块不露面）。
 */
import { useState } from "react";
import Icon from "../Icon";
import { useConfirm } from "../ConfirmDialog";
import AddAccountDialog from "./AddAccountDialog";
import ProviderMark from "./ProviderMark";
import { accountWindows, ago, clock, levelOf, resetIn, usedText, windowShort } from "./format";
import type { AccountsState } from "./useAccounts";
import { removeAccount, renameAccount, type AccountProvider, type AccountsView, type CliAccount } from "../../api/accounts";
import { errText } from "../../lib/errText";
import type { QuotaProvider } from "../../api/quota";

const switchedNote = (label: string) => `正在跑的 ${label} 会话下一条消息起用新账号，对话、记忆和任务进度都还在。`;

export default function AccountsSection({ acc, thresholds, quota = [], onSwitched }: {
  acc: AccountsState;
  thresholds: number[];
  /** 额度监控读到的各家当前登录的额度：终端里登录、还没存进账号库的那个号，卡片上的数从这里来 */
  quota?: QuotaProvider[];
  /** 切换成功后（额度面板那张卡要重读当前账号的数） */
  onSwitched?: () => void;
}) {
  const { view } = acc;
  const [dialog, setDialog] = useState<{ provider: AccountProvider; relogin?: CliAccount } | null>(null);
  // 登录 / 切换成功的那句话只属于那一家：以前是一份共用的，在三家各显示一遍（2026-12-15）
  const [done, setDone] = useState<{ pid: string; msg: string } | null>(null);
  const [thrEdit, setThrEdit] = useState<string | null>(null);

  if (acc.hidden || !view) return null;

  const after = (pid: string, v: AccountsView, msg: string) => { acc.setView(v); setDone({ pid, msg }); };

  return (
    <div className="acx">
      <div className="acx-global">
        <button type="button" className={"qp-chip" + (view.resume ? " on" : "")}
                onClick={() => void acc.saveSettings({ resume: !view.resume })}>
          撞上限自动续 {view.resume ? "开" : "关"}
        </button>
        <small>额度用完时，有别的号就换号接着做，没有就等重置后接着做</small>
      </div>
      {/* 出错只说一次（以前在每一家下面各显示一遍） */}
      {acc.err && <div className="qp-alert">{acc.err}</div>}
      {view.providers.map((p) => (
        <ProviderAccounts key={p.id} p={p} acc={acc} thresholds={thresholds} liveQuota={quota.find((q) => q.id === p.id) || null}
                          onAdd={() => setDialog({ provider: p })}
                          onRelogin={(a) => setDialog({ provider: p, relogin: a })}
                          onDone={(msg) => { setDone({ pid: p.id, msg }); onSwitched?.(); }}
                          done={done?.pid === p.id ? done.msg : ""}
                          thrEdit={thrEdit} setThrEdit={setThrEdit} />
      ))}
      {dialog && (
        <AddAccountDialog provider={dialog.provider.id} label={dialog.provider.label}
                          relogin={dialog.relogin?.label}
                          onClose={() => setDialog(null)}
                          onDone={(v) => {
                            setDialog(null);
                            const who = v.providers.find((x) => x.id === dialog.provider.id)?.accounts.find((a) => a.id === v.added);
                            after(dialog.provider.id, v, v.same_as_live
                              ? `登录的就是当前在用的账号（${who?.label || ""}），已更新它的登录。要添加别的账号，浏览器里先退出这个号再登录。`
                              : v.activated ? `已登录 ${who?.label || "新账号"}，现在就在用它。`
                              : dialog.relogin ? `${who?.label || "这个账号"} 已重新登录。` : `已添加 ${who?.label || "新账号"}，需要时点「切换」就能用它。`);
                          }} />
      )}
    </div>
  );
}

function ProviderAccounts({ p, acc, thresholds, liveQuota, onAdd, onRelogin, onDone, done, thrEdit, setThrEdit }: {
  p: AccountProvider; acc: AccountsState; thresholds: number[]; liveQuota: QuotaProvider | null;
  onAdd: () => void; onRelogin: (a: CliAccount) => void; onDone: (msg: string) => void; done: string;
  thrEdit: string | null; setThrEdit: (v: string | null) => void;
}) {
  const view = acc.view!;
  const last = "to" in p.last_switch ? p.last_switch : null;
  const suggest = p.accounts.find((a) => a.id === p.suggest) || null;
  const active = p.accounts.find((a) => a.active) || null;

  const doSwitch = async (a: CliAccount) => {
    const v = await acc.switchTo(p.id, a.id);
    if (v) onDone(`已切到 ${a.label}。${switchedNote(p.label)}`);
  };

  return (
    <section className="acx-sec" aria-label={`${p.label} 账号`}>
      <div className="acx-hd">
        <div className="acx-title">
          <ProviderMark id={p.id} label={p.label} size={22} />
          <div>
            <b>{p.label} 账号</b>
            <small>额度用完点一下切到另一个号，对话和记忆不受影响</small>
          </div>
        </div>
        {!p.unsupported && (
          <div className="qp-actions">
            {p.accounts.length > 1 && (
              <>
                <button type="button" className={"qp-chip" + (view.auto_switch ? " on" : "")}
                        title={`开着时每 5 分钟看一次：当前账号剩 ≤ ${view.switch_at}% 就自动切到剩得最多的号`}
                        onClick={() => void acc.saveSettings({ auto: !view.auto_switch })}>
                  自动切换 {view.auto_switch ? "开" : "关"}
                </button>
                {thrEdit === null ? (
                  <button type="button" className="qp-link" onClick={() => setThrEdit(String(view.switch_at))}
                          title="当前账号剩得不超过这个百分数时自动切">剩 ≤ {view.switch_at}% 时切</button>
                ) : (
                  <span className="acx-thr">
                    剩 ≤ <input className="qp-thr-in acx-thr-in" value={thrEdit} inputMode="numeric" autoFocus
                                onChange={(e) => setThrEdit(e.target.value.replace(/[^\d]/g, ""))}
                                onKeyDown={(e) => { if (e.key === "Escape") setThrEdit(null); }} />%
                    <button type="button" className="qp-link"
                            onClick={async () => { if (await acc.saveSettings({ at_left: Number(thrEdit) })) setThrEdit(null); }}>保存</button>
                    <button type="button" className="qp-link muted" onClick={() => setThrEdit(null)}>取消</button>
                  </span>
                )}
                <button type="button" className="qp-btn" onClick={() => void acc.refresh()} disabled={!!acc.busy}
                        title="把每个账号的额度都重读一遍（不花额度）">
                  <Icon name="regenerate" size={14} className={acc.busy === "refresh" ? "qp-spin" : ""} />
                  {acc.busy === "refresh" ? "正在读…" : "刷新账号"}
                </button>
              </>
            )}
            {p.terminal_hook !== null && view.resume && (
              <button type="button" className={"qp-chip" + (p.terminal_hook ? " on" : "")}
                      title={`在服务器的 ${p.label} 设置里装一个钩子：终端里开的会话撞上限后，也会自动换号或等重置再接着做`}
                      onClick={() => void acc.setHook(p.id, !p.terminal_hook)}>
                终端会话也续 {p.terminal_hook ? "开" : "关"}
              </button>
            )}
            <button type="button" className="qp-btn primary" onClick={onAdd}><Icon name="plus" size={14} />添加账号</button>
          </div>
        )}
      </div>

      {p.unsupported ? <p className="acx-empty">{p.unsupported}</p> : (
        <>
          {done && <div className="acx-done"><Icon name="circle-check" size={14} /><span>{done}</span></div>}
          {last?.reverted && active && (
            <div className="qp-alert">
              {clock(last.at)} 切到了 {last.to_label || "另一个账号"}，现在用的又是 {active.label}：可能是有正在跑的 {p.label} 会话把旧登录写了回来，
              或者在终端里换了号。需要的话再切一次。
            </div>
          )}
          {suggest && active && (
            <div className="acx-suggest">
              <span>{active.label} 剩 {Math.round(active.usable_left ?? 0)}%，{suggest.label} 还剩 {Math.round(suggest.usable_left ?? 0)}%</span>
              <button type="button" className="qp-btn primary" disabled={!!acc.busy} onClick={() => void doSwitch(suggest)}>
                <Icon name="swap" size={13} />切到 {suggest.label}
              </button>
            </div>
          )}

          {/* 当前登录着、但还没存进账号库的号（在终端里登录的）也是一张卡，和存进来的一样标「当前在用」，
              额度取额度监控读到的；不复制任何登录文件。三家看起来一个样（2026-12-15）。 */}
          {p.accounts.length === 0 && !p.live ? (
            <p className="acx-empty">{p.label} 现在没有登录。添加一个账号后，之后点一下就能在几个账号之间切换。</p>
          ) : (
            <div className="acx-list">
              {p.live && !p.live.managed && <LiveCard label={p.live.label} q={liveQuota} thresholds={thresholds} />}
              {p.accounts.map((a) => (
                <AccountCard key={a.id} p={p} a={a} acc={acc} thresholds={thresholds} suggested={a.id === p.suggest}
                             onSwitch={() => void doSwitch(a)} onRelogin={() => onRelogin(a)} />
              ))}
            </div>
          )}
          {p.live && !p.live.managed && (
            <p className="acx-hint">
              {p.accounts.length === 0
                ? `再添加一个账号时，${p.live.label} 会一起存进来，之后点一下就能在它们之间切换。`
                : `${p.live.label} 是在终端里登录的，还不在账号库里，下次读额度时会自动收进来。`}
            </p>
          )}
          {last && !last.reverted && (
            <p className="acx-hint">
              {clock(last.at)} {last.auto ? "自动" : ""}从 {last.from_label || "—"} 切到 {last.to_label || "—"}{last.reason ? `（${last.reason}）` : ""}
            </p>
          )}
        </>
      )}
    </section>
  );
}

function AccountCard({ p, a, acc, thresholds, suggested, onSwitch, onRelogin }: {
  p: AccountProvider; a: CliAccount; acc: AccountsState; thresholds: number[]; suggested: boolean;
  onSwitch: () => void; onRelogin: () => void;
}) {
  const confirm = useConfirm();
  const [naming, setNaming] = useState<string | null>(null);
  const q = a.quota;
  const switching = acc.busy === "switch:" + a.id;
  const needLogin = q?.status === "error" && q.error_kind === "not_logged_in";

  const saveName = async () => {
    if (naming === null) return;
    try { acc.setView(await renameAccount(p.id, a.id, naming)); setNaming(null); } catch (e) { acc.setErr(errText(e)); }
  };
  const remove = async () => {
    const ok = await confirm({
      title: `移除 ${a.label}？`, danger: true, icon: "🗑", confirmText: "移除",
      message: "删掉服务器上存的这个账号的登录副本。账号本身不受影响，之后要用再「添加账号」登录一次就行。",
    });
    if (!ok) return;
    try { acc.setView(await removeAccount(p.id, a.id)); } catch (e) { acc.setErr(errText(e)); }
  };

  return (
    <div className={"acx-card" + (a.active ? " is-active" : "") + (suggested ? " is-suggest" : "")}>
      <div className="acx-card-hd">
        {naming === null ? (
          <span className="acx-name">
            <b title={a.email || a.label}>{a.label}</b>
            {a.limited_until ? (
              <small className="acx-limited" title="撞上限后先不换到它；到点或读到额度恢复就又能用">用完了 · {clock(a.limited_until)} 重置</small>
            ) : (
              <small>{[q?.plan, a.name && a.email ? a.email : ""].filter(Boolean).join(" · ") || " "}</small>
            )}
          </span>
        ) : (
          <span className="acx-name acx-naming">
            <input className="acx-in" value={naming} maxLength={40} autoFocus placeholder="备注名"
                   onChange={(e) => setNaming(e.target.value)}
                   onKeyDown={(e) => { if (e.key === "Enter") void saveName(); if (e.key === "Escape") setNaming(null); }} />
            <button type="button" className="qp-link" onClick={() => void saveName()}>保存</button>
          </span>
        )}
        {a.active ? <span className="acx-badge">当前在用</span> : (
          <button type="button" className={"qp-btn" + (suggested ? " primary" : "")} disabled={!!acc.busy || needLogin}
                  onClick={onSwitch} title={needLogin ? "这个账号的登录失效了，先重新登录" : `切到 ${a.label}`}>
            {switching ? <><Icon name="regenerate" size={13} className="qp-spin" />切换中…</> : <><Icon name="swap" size={13} />切换</>}
          </button>
        )}
      </div>

      <QuotaLines q={q} thresholds={thresholds} needLogin={needLogin} />

      <div className="acx-card-ft">
        <span>{a.quota_at ? `${ago(a.quota_at)}读取` : ""}</span>
        <span className="acx-tools">
          {(needLogin || !a.active) && (
            <button type="button" className={"qp-link" + (needLogin ? "" : " muted")} onClick={onRelogin}>重新登录</button>
          )}
          <button type="button" className="acx-icon" title="改备注名" aria-label="改备注名" onClick={() => setNaming(a.name)}>
            <Icon name="edit" size={13} />
          </button>
          {!a.active && (
            <button type="button" className="acx-icon" title="移除这个账号" aria-label="移除这个账号" onClick={() => void remove()}>
              <Icon name="trash" size={13} />
            </button>
          )}
        </span>
      </div>
    </div>
  );
}

/** 卡片上的额度：管整个号的那几个窗口（format.accountWindows），读不到就照实写原因。存进来的号和终端里登录的号共用。 */
function QuotaLines({ q, thresholds, needLogin = false }: { q: QuotaProvider | null; thresholds: number[]; needLogin?: boolean }) {
  const ws = q?.status === "ok" ? accountWindows(q.windows) : [];
  if (!ws.length) {
    return (
      <p className="acx-q-note">
        {!q ? "还没读过额度" : q.status === "no_quota" ? "按量计费，没有订阅额度" : (q.error || "没读到额度")}
        {q?.next_step && q.status === "error" && !needLogin ? <small>{q.next_step}</small> : null}
      </p>
    );
  }
  return (
    <>
      {ws.map((w) => {
        const lv = levelOf(w.left_pct, thresholds);
        return (
          <div className="qp-win" key={w.key}>
            <div className="qp-win-top"><span>{windowShort(w)}</span><b className={"lv-" + lv}>{usedText(w)}</b></div>
            <span className={"qp-bar lv-" + lv}><i style={{ width: `${Math.max(0, Math.min(100, w.used_pct))}%` }} /></span>
            <div className="qp-win-foot"><span>剩 {Math.round(w.left_pct)}%</span><span title={clock(w.resets_at)}>{resetIn(w.resets_at)}</span></div>
          </div>
        );
      })}
    </>
  );
}

/** 当前登录着、还没存进账号库的号（在终端里登录的）：只读，额度来自额度监控，不能改名 / 移除（库里没有它）。 */
function LiveCard({ label, q, thresholds }: { label: string; q: QuotaProvider | null; thresholds: number[] }) {
  return (
    <div className="acx-card is-active">
      <div className="acx-card-hd">
        <span className="acx-name">
          <b>{label}</b>
          <small>{[q?.plan, "终端里登录的"].filter(Boolean).join(" · ")}</small>
        </span>
        <span className="acx-badge">当前在用</span>
      </div>
      <QuotaLines q={q} thresholds={thresholds} needLogin={q?.status === "error" && q.error_kind === "not_logged_in"} />
      <div className="acx-card-ft">
        <span>{q?.fetched_at ? `${ago(q.fetched_at)}读取` : ""}</span>
        <span className="acx-tools"><small>还没存进账号库</small></span>
      </div>
    </div>
  );
}
