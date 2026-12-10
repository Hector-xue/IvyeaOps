/**
 * 服务器监控 → AI 额度：各家 AI 命令行（Claude Code / Codex / Antigravity / Grok）的订阅额度。
 *
 * 参照 VibeBar：左边一块 180° 仪表看「最紧的那一家」，右边每家一张卡列出每个窗口（5 小时 / 本周…）。
 * 数据全由后端经各家官方命令行的本地接口读取（不碰登录凭据），这里只读缓存 + 手动刷新 + 两个设置。
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import Icon from "../Icon";
import { getQuota, refreshQuota, saveQuotaSettings, type QuotaView } from "../../api/quota";
import { errText } from "../../lib/errText";
import ProviderCard from "./ProviderCard";
import QuotaGauge from "./QuotaGauge";
import { ago, clock, levelOf, resetIn, tightest } from "./format";
import "../../styles/quota.css";

export default function QuotaPanel() {
  const [view, setView] = useState<QuotaView | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [pick, setPick] = useState<string>("");
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");

  const load = useCallback(() => getQuota().then(setView).catch((e) => setErr(errText(e))), []);
  useEffect(() => {
    void load();
    const t = window.setInterval(load, 60_000);   // 只读缓存，便宜；真正去问命令行是后台 20–40 分钟一次
    return () => window.clearInterval(t);
  }, [load]);

  const refresh = async () => {
    setBusy(true); setErr("");
    try {
      const v = await refreshQuota();
      setView(v);
      if (v.cooldown) setErr(`刚刚刷新过，${Math.ceil(v.cooldown)} 秒后再试`);
    } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const save = async (body: { auto?: boolean; alert_pct?: number[] }) => {
    try { setView(await saveQuotaSettings(body)); setEditing(false); setErr(""); } catch (e) { setErr(errText(e)); }
  };

  // 从收件箱点过来（/servmon#quota）：读到数据后滚到这一块
  const arrived = !!view;
  useEffect(() => {
    if (arrived && window.location.hash === "#quota") document.getElementById("quota")?.scrollIntoView({ block: "start" });
  }, [arrived]);

  const providers = view?.providers || [];
  const live = providers.filter((p) => p.status === "ok" && p.windows.length);
  // 默认看最紧的那一家；用户点了哪张卡就看哪家
  const focus = useMemo(() => {
    const chosen = providers.find((p) => p.id === pick && p.status === "ok");
    return chosen || [...live].sort((a, b) => (a.left_pct ?? 101) - (b.left_pct ?? 101))[0] || null;
  }, [providers, live, pick]);
  const fw = focus ? tightest(focus.windows) : null;
  const thr = view?.thresholds || [20, 10, 5];
  const neverRead = !!view && !view.refreshed_at;

  return (
    <section className="qp" id="quota">
      <div className="smx-section-hd qp-hd">
        <div>
          <h2>AI 额度</h2>
          <p>经各家官方命令行读取订阅额度，不碰登录凭据、不花额度</p>
        </div>
        <div className="qp-actions">
          <span className="qp-meta">
            {view?.refreshed_at ? `${ago(view.refreshed_at)}更新` : "还没读过"}
            {view?.auto && view.next_at ? ` · 下次约 ${clock(view.next_at).slice(6)}` : ""}
          </span>
          <button type="button" className={"qp-chip" + (view?.auto ? " on" : "")} disabled={!view}
                  title={`开着时后台随机 ${view?.interval_min?.[0] ?? 20}–${view?.interval_min?.[1] ?? 40} 分钟读一次`}
                  onClick={() => view && save({ auto: !view.auto })}>
            自动刷新 {view?.auto ? "开" : "关"}
          </button>
          <button type="button" className="qp-btn" onClick={refresh} disabled={busy}>
            <Icon name="regenerate" size={14} className={busy ? "qp-spin" : ""} />{busy ? "正在读…" : "刷新"}
          </button>
        </div>
      </div>

      {err && <div className="qp-alert">{err}</div>}

      {!view ? <div className="qp-skel" /> : neverRead && !busy ? (
        <div className="qp-empty">
          <p>还没读过额度。服务启动后几分钟内会自动读一次，也可以现在就读。</p>
          <button type="button" className="qp-btn primary" onClick={refresh}>现在读一次</button>
        </div>
      ) : (
        <div className="qp-grid">
          <div className="qp-focus">
            <div className="qp-focus-hd">
              <b>{focus ? focus.label : "暂无可读的额度"}</b>
              {fw && <span>{fw.label}</span>}
            </div>
            <QuotaGauge left={fw ? fw.left_pct : null} level={levelOf(fw?.left_pct, thr)}
                        caption={fw ? "剩余" : "—"} sub={fw ? resetIn(fw.resets_at) : undefined} />
            <div className="qp-thr">
              <span>提醒阈值</span>
              {editing ? (
                <>
                  <input className="qp-thr-in" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="20,10,5" autoFocus />
                  <button type="button" className="qp-link" onClick={() => save({ alert_pct: draft.split(/[,，\s]+/).map(Number).filter((n) => n > 0 && n < 100) })}>保存</button>
                  <button type="button" className="qp-link muted" onClick={() => setEditing(false)}>取消</button>
                </>
              ) : (
                <>
                  {thr.map((t) => <i key={t}>{t}%</i>)}
                  <button type="button" className="qp-link" onClick={() => { setDraft(thr.join(",")); setEditing(true); }}>改</button>
                </>
              )}
            </div>
            <p className="qp-hint">剩余额度跌到这几档时进收件箱；想同时推到飞书等渠道，在「系统配置 → 通知与 AI 预算」里勾上「AI 命令行的订阅额度快用完了」。</p>
          </div>
          <div className="qp-list">
            {providers.map((p) => (
              <ProviderCard key={p.id} p={p} thresholds={thr} selected={focus?.id === p.id}
                            onSelect={() => setPick(p.id)} />
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
