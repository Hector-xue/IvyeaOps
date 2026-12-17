/**
 * 一个 Bot 记下的（关于你和你的店，ADR-0084）：看、加一句、删一条、整理（去重 + 留最新的）、清空。
 * 执行卡片和在「对话」里聊天时它会带着这些；学到新的会自己记（回答末尾的记忆段）。记忆按人分，别人看不到你的。
 */
import { useEffect, useState } from "react";
import AppDialog from "../../components/AppDialog";
import { Button, EmptyState, Notice } from "../../components/ds";
import Icon from "../../components/Icon";
import { useConfirm } from "../../components/ConfirmDialog";
import type { Bot } from "../../api/bots";
import {
  addBotMemory, botMemory, clearBotMemory, removeBotMemory, tidyBotMemory, type MemoryItem,
} from "../../api/botsExtras";
import { errText } from "../../lib/errText";
import { ago } from "./labels";
import { announceBots } from "./useBots";

const SOURCE: Record<string, string> = { card: "做卡时记的", home: "对话里记的", manual: "你加的", distill: "从对话提炼的" };

export default function MemoryDialog({ bot, onClose }: { bot: Bot; onClose: () => void }) {
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const [max, setMax] = useState(40);
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const confirm = useConfirm();
  const apply = (r: { items: MemoryItem[]; max?: number }) => {
    setItems([...r.items].sort((a, b) => b.at - a.at));
    if (r.max) setMax(r.max);
    announceBots();
  };
  const run = async (fn: () => Promise<{ items: MemoryItem[]; max?: number; removed?: number }>, done = "") => {
    setErr("");
    try {
      const r = await fn();
      apply(r);
      setNote(r.removed !== undefined ? (r.removed ? `整理掉 ${r.removed} 条重复的` : "没有重复的") : done);
    } catch (e) {
      setErr(errText(e, "没做成"));
    }
  };
  useEffect(() => {
    botMemory(bot.id).then(apply).catch((e) => setErr(errText(e, "读不到记忆")));
  }, [bot.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const add = () => {
    if (!text.trim()) return;
    void run(() => addBotMemory(bot.id, text.trim())).then(() => setText(""));
  };
  const clear = async () => {
    if (!(await confirm({ title: `清空 ${bot.label} 记下的？`, message: "只清你自己的；别人的不受影响。", confirmText: "清空", danger: true }))) return;
    void run(() => clearBotMemory(bot.id), "清空了");
  };

  return (
    <AppDialog title={`${bot.label} · 记下的`} onClose={onClose} width={600}>
      <div className="bxe-mem">
        <p className="bw-pd-lead">它做事和跟你聊天时都带着这些；学到新的会自己记下。只有你看得到你的这一份。</p>
        <div className="bxe-mem-add">
          <input value={text} maxLength={300} placeholder="加一句要它记住的，比如：报价一律用美元"
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} aria-label="要它记住的" />
          <Button kind="primary" size="sm" disabled={!text.trim()} onClick={add}>记下</Button>
        </div>
        {err && <Notice tone="bad">{err}</Notice>}
        {items === null ? <div className="bx-loading">读取中…</div> : items.length === 0 ? (
          <EmptyState icon="brain" compact title="还没记下什么" desc="做几张卡、或者在「对话」里交代几句规矩，它就会记。" />
        ) : (
          <ul className="bxe-mem-list scroll-thin">
            {items.map((m) => (
              <li key={m.id}>
                <span className="bxe-mem-text">{m.text}</span>
                <em>{SOURCE[m.source?.kind || ""] || ""} · {ago(m.at)}</em>
                <button type="button" className="bw-icon-btn" aria-label="删掉这条" title="删掉这条"
                  onClick={() => void run(() => removeBotMemory(bot.id, m.id))}><Icon name="x" size={12} /></button>
              </li>
            ))}
          </ul>
        )}
        <div className="bw-pd-acts">
          <span className="bx-muted">{items ? `${items.length} / ${max} 条` : ""}{note ? ` · ${note}` : ""}</span>
          <span className="bw-grow" />
          {!!items?.length && <Button kind="ghost" size="sm" icon="trash" onClick={() => void clear()}>清空</Button>}
          {(items?.length || 0) > 1 && <Button size="sm" onClick={() => void run(() => tidyBotMemory(bot.id))}>整理</Button>}
          <Button size="sm" onClick={onClose}>关闭</Button>
        </div>
      </div>
    </AppDialog>
  );
}
