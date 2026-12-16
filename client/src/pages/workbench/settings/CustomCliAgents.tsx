/**
 * 系统配置 → 智能体 →「更多命令行智能体」（ADR-0081）。
 *
 * 常见几家（Gemini CLI、Qwen Code、opencode、Cursor Agent…）本机装没装自动探测；装了的点「接入」就进智能体列表，
 * Bot 中控、任务台、全局智能体都能用。没装的给官网链接。预设对不上本机版本时，探测会在上面的列表里说清楚。
 * 自己的命令行收在「自己填命令」里（一般用不到）。
 */
import { useCallback, useEffect, useState } from "react";
import {
  getCustomAgents, saveCustomAgents,
  type CustomAgentItem, type CustomAgentsOverview,
} from "../../../api/globalAgent";
import { errText } from "../../../lib/errText";
import Fold from "./Fold";

function toItems(d: CustomAgentsOverview): CustomAgentItem[] {
  return [
    ...d.presets.filter((p) => p.enabled).map((p) => ({ preset: p.key, enabled: true })),
    ...d.custom.map(({ id: _id, ...rest }) => rest),
  ];
}

export default function CustomCliAgents({ onChanged }: { onChanged: () => void }) {
  const [data, setData] = useState<CustomAgentsOverview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const [form, setForm] = useState({ key: "", label: "", bin: "", args: "-p {prompt}", write_args: "", check: "" });
  const load = useCallback(() => getCustomAgents().then(setData).catch((e) => setErr(errText(e, "读不到"))), []);
  useEffect(() => { void load(); }, [load]);
  const save = async (items: CustomAgentItem[], what: string) => {
    setBusy(what);
    setErr("");
    try {
      setData(await saveCustomAgents(items));
      onChanged();
    } catch (e) {
      setErr(errText(e, "没存上"));
    }
    setBusy("");
  };
  if (!data) return <div className="agx-muted">{err || "正在查本机装了哪些…"}</div>;
  const base = toItems(data);
  const installed = data.presets.filter((p) => p.installed);
  const missing = data.presets.filter((p) => !p.installed);
  const split = (s: string) => s.trim().split(/\s+/).filter(Boolean);
  return (
    <div className="agx-cli">
      {installed.length === 0 && <p className="agx-muted">本机还没装下面这些命令行智能体。装好以后这里会自动出现「接入」。</p>}
      <ul className="agx-cli-list">
        {installed.map((p) => (
          <li key={p.key}>
            <b>{p.label}</b><span className="agx-meta">{p.bin}</span>
            {p.enabled ? (
              <><span className="agx-ok">已接入</span>
                <button type="button" className="dsx-btn sm" disabled={!!busy}
                  onClick={() => void save(base.filter((x) => !("preset" in x && x.preset === p.key)), p.key)}>停用</button></>
            ) : (
              <button type="button" className="dsx-btn sm primary" disabled={!!busy}
                onClick={() => void save([...base, { preset: p.key, enabled: true }], p.key)}>{busy === p.key ? "接入中…" : "接入"}</button>
            )}
          </li>
        ))}
        {data.custom.map((c) => (
          <li key={c.key}>
            <b>{c.label}</b><span className="agx-meta">{c.bin} {c.args.join(" ")}</span><span className="agx-ok">自己填的</span>
            <button type="button" className="dsx-btn sm" disabled={!!busy}
              onClick={() => void save(base.filter((x) => !("key" in x && x.key === c.key)), c.key)}>删掉</button>
          </li>
        ))}
      </ul>
      {missing.length > 0 && (
        <p className="agx-muted agx-cli-missing">还能接（本机没装）：{missing.map((p, i) => (
          <span key={p.key}>{i > 0 && "、"}<a href={p.home} target="_blank" rel="noreferrer">{p.label}</a></span>
        ))}</p>
      )}
      <Fold id="custom-cli-own" title="自己填命令" nav={false} sub summary="预设里没有的命令行，按它的一次性用法填">
        <div className="agx-cli-form">
          <input className="hs-input" placeholder="名字（小写字母数字，例：mycli）" value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
          <input className="hs-input" placeholder="显示名" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
          <input className="hs-input" placeholder="可执行文件（例：mycli 或 /usr/local/bin/mycli）" value={form.bin} onChange={(e) => setForm({ ...form, bin: e.target.value })} />
          <input className="hs-input" placeholder="参数，{prompt} 是任务原文（例：run --quiet {prompt}）" value={form.args} onChange={(e) => setForm({ ...form, args: e.target.value })} />
          <input className="hs-input" placeholder="允许改文件时额外加的参数（可空，例：--yes）" value={form.write_args} onChange={(e) => setForm({ ...form, write_args: e.target.value })} />
          <input className="hs-input" placeholder="它的 --help 里必须有的词（可空，用来核对版本）" value={form.check} onChange={(e) => setForm({ ...form, check: e.target.value })} />
          <button type="button" className="dsx-btn sm primary" disabled={!form.key || !form.bin || !form.args.includes("{prompt}") || !!busy}
            onClick={() => void save([...base, { key: form.key.trim().toLowerCase(), label: form.label || form.key, bin: form.bin.trim(),
              args: split(form.args), write_args: split(form.write_args), check: form.check.trim(), enabled: true }], "custom")
              .then(() => setForm({ key: "", label: "", bin: "", args: "-p {prompt}", write_args: "", check: "" }))}>加上</button>
        </div>
      </Fold>
      {err && <div className="agx-bad">{err}</div>}
    </div>
  );
}
