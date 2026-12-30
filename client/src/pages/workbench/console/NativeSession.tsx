import { useRef, useState } from "react";
import type { ConsoleAgent } from "../../../api/globalAgent";
import Icon from "../../../components/Icon";
import Pop from "../../../components/Pop";
import ProviderMark from "../../../components/quota/ProviderMark";

/** 只展示后端已绑定的原生会话。复制编号不会发送消息，也不会切换或接管会话。 */
export default function NativeSession({ agent, id }: { agent: ConsoleAgent; id: string }) {
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState("");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(id);
      setResult("已复制");
    } catch {
      setResult("请长按或选中上方编号复制");
    }
  };
  return (
    <>
      <button ref={anchor} type="button" className="cc-native-session" aria-expanded={open} aria-haspopup="dialog"
        onClick={() => { setOpen(!open); setResult(""); }}>
        <ProviderMark id={agent.agent} label={agent.label} size={22} />
        <span>{agent.label} · 原生会话</span>
        <Icon name="chev-down" size={13} />
      </button>
      <Pop anchor={anchor} open={open} onClose={() => setOpen(false)} align="end" className="cc-native-info"
        width={360} label={agent.label + " 原生会话"}>
        <div className="pop-list">
          <strong>{agent.label} 会话编号</strong>
          <code>{id}</code>
          {agent.session_hint && <span>{agent.session_hint}</span>}
        </div>
        <div className="pop-foot split">
          <button type="button" className="pop-act" onClick={() => void copy()}>
            <Icon name="copy" size={14} /><span role="status">{result || "复制编号"}</span>
          </button>
          <button type="button" className="pop-act" onClick={() => { setOpen(false); anchor.current?.focus(); }}>关闭</button>
        </div>
      </Pop>
    </>
  );
}
