import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import { errText } from "../../../lib/errText";
import { Field, SecretInput, TxtInput } from "./fields";

type Choice = { id: string; label: string };
type Status = { ok: boolean; provider?: string; label?: string; configured?: boolean; detail?: string;
  need_provider?: boolean; choices?: Choice[] };

/**
 * 网页搜索：只填一个密钥，是哪一家由 Agent 认（按密钥长相），并真打一次才算数。
 * 认不出来才让选 —— 不逐家试，那等于把密钥挨个发给不相干的公司。
 */
export default function SearchSection({ onStatus }: { onStatus?: (s: Status) => void }) {
  const [st, setSt] = useState<Status | null>(null);
  const [key, setKey] = useState("");
  const [base, setBase] = useState("");
  const [adv, setAdv] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [choices, setChoices] = useState<Choice[]>([]);

  const load = async () => {
    try {
      const { data } = await api.get<Status>("/settings/search");
      setSt(data); onStatus?.(data);
    } catch (e) { setMsg({ ok: false, text: errText(e, "读取失败") }); }
  };
  useEffect(() => { void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const save = async (body: Record<string, unknown>) => {
    setBusy(true); setMsg(null);
    try {
      const { data } = await api.post<Status>("/settings/search", body, { timeout: 60000 });
      if (data.ok) {
        setKey(""); setBase(""); setChoices([]);
        setSt(data); onStatus?.(data);
        setMsg({ ok: true, text: data.configured ? `已连上 ${data.label}` : "已改回内置搜索" });
      } else {
        setChoices(data.choices || []);
        setMsg({ ok: false, text: data.detail || "没有连上" });
      }
    } catch (e) { setMsg({ ok: false, text: errText(e, "请求失败") }); }
    finally { setBusy(false); }
  };

  return (
    <div className="hs-search">
      {(() => {
        const now = st ? (st.ok ? `正在用：${st.label || "内置（免密钥）"}` : st.detail) : "读取中…";
        return now ? <div className="hs-search-now">{now}</div> : null;
      })()}
      <Field label="搜索服务密钥" hint="博查、Tavily、Brave、Serper 都行，自动识别。不填就用内置的。">
        <SecretInput value={key} onChange={setKey} placeholder={st?.configured ? "已配置，填新的会替换" : "粘贴密钥"} />
      </Field>
      {!!choices.length && (
        <div className="hs-test-row">
          {choices.map((c) => (
            <button key={c.id} type="button" className="hs-test-btn" disabled={busy || !key.trim()}
                    onClick={() => void save({ api_key: key.trim(), provider: c.id })}>{c.label}</button>
          ))}
        </div>
      )}
      {adv && (
        <Field label="自建 SearXNG 地址" hint="要开启 JSON 输出">
          <TxtInput value={base} onChange={setBase} placeholder="https://search.example.com" />
        </Field>
      )}
      <div className="hs-test-row hs-search-acts">
        <button type="button" className="hs-save-btn" disabled={busy || (!key.trim() && !base.trim())}
                onClick={() => void save(key.trim() ? { api_key: key.trim() } : { base_url: base.trim() })}>
          {busy ? "连接中…" : "连接"}
        </button>
        {st?.configured && <button type="button" className="hs-test-btn" disabled={busy} onClick={() => void save({ clear: true })}>改回内置</button>}
        {!adv && <button type="button" className="hs-link-btn" onClick={() => setAdv(true)}>用自建的 SearXNG</button>}
        {msg && <span className={"hs-test-result " + (msg.ok ? "ok" : "err")}>{msg.ok ? "✓" : "✗"} {msg.text}</span>}
      </div>
    </div>
  );
}
