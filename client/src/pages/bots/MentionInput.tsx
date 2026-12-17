/**
 * 能 @ 点名的输入框：打「@」弹出 Bot 列表（智能体 / 分身 / 程序），↑↓ 选、Enter 或 Tab 插入、Esc 关。
 * 列表贴在输入框下面、不抢焦点（一直在输入框里打字）。插进去的是 `@名字 `，后端按名字认（prompts.mentioned）。
 *
 * 用在新工作单的目标框（点名谁来做）和卡片的插话框（开头 @ 某个 Bot = 转给它）。
 */
import { forwardRef, useImperativeHandle, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { Bot } from "../../api/bots";
import BotMark from "./BotMark";

export type MentionInputHandle = { focus: () => void };

type Props = {
  value: string;
  onChange: (v: string) => void;
  roster: Bot[];
  rows?: number;
  maxLength?: number;
  placeholder?: string;
  className?: string;
  /** Ctrl/⌘ + Enter */
  onSubmit?: () => void;
  /** 程序 Bot 能不能被点名（插话转派时不行：程序卡只交给程序） */
  includeProgram?: boolean;
  ariaLabel?: string;
};

/** 光标前面是不是正在打一个 @（返回 @ 的位置和已经打的字） */
function activeAt(text: string, caret: number): { start: number; q: string } | null {
  const before = text.slice(0, caret);
  const m = /(^|\s)@([^\s@]{0,16})$/.exec(before);
  return m ? { start: caret - m[2].length - 1, q: m[2] } : null;
}

const MentionInput = forwardRef<MentionInputHandle, Props>(function MentionInput(
  { value, onChange, roster, rows = 3, maxLength, placeholder, className = "", onSubmit, includeProgram = true, ariaLabel }, ref,
) {
  const ta = useRef<HTMLTextAreaElement>(null);
  const [at, setAt] = useState<{ start: number; q: string } | null>(null);
  const [idx, setIdx] = useState(0);
  useImperativeHandle(ref, () => ({ focus: () => ta.current?.focus() }), []);

  const options = useMemo(() => {
    if (!at) return [];
    const q = at.q.toLowerCase();
    return roster
      .filter((b) => b.enabled && (includeProgram || b.kind !== "program"))
      .filter((b) => !q || b.label.toLowerCase().replace(/\s/g, "").includes(q) || (b.role || "").toLowerCase().includes(q))
      .sort((a, b) => Number(b.ready) - Number(a.ready))
      .slice(0, 8);
  }, [at, roster, includeProgram]);

  const sync = (text: string, caret: number) => {
    const a = activeAt(text, caret);
    setAt(a);
    setIdx(0);
  };

  const pick = (b: Bot) => {
    if (!at) return;
    const name = b.label.replace(/\s/g, "");
    const next = value.slice(0, at.start) + "@" + name + " " + value.slice(at.start + 1 + at.q.length);
    onChange(maxLength ? next.slice(0, maxLength) : next);
    setAt(null);
    const caret = at.start + name.length + 2;
    requestAnimationFrame(() => { ta.current?.focus(); ta.current?.setSelectionRange(caret, caret); });
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (at && options.length) {
      if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => (i + 1) % options.length); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => (i - 1 + options.length) % options.length); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(options[idx]); return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setAt(null); return; }
    }
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && onSubmit) { e.preventDefault(); onSubmit(); }
  };

  const groups: { key: string; label: string; items: Bot[] }[] = [
    { key: "agent", label: "智能体", items: options.filter((b) => b.kind === "agent" && !b.persona) },
    { key: "persona", label: "分身", items: options.filter((b) => !!b.persona) },
    { key: "program", label: "程序", items: options.filter((b) => b.kind === "program") },
  ].filter((g) => g.items.length);

  return (
    <div className={"bw-mention " + className}>
      <textarea
        ref={ta}
        value={value}
        rows={rows}
        maxLength={maxLength}
        placeholder={placeholder}
        aria-label={ariaLabel}
        aria-autocomplete="list"
        aria-expanded={!!(at && options.length)}
        onChange={(e) => { onChange(e.target.value); sync(e.target.value, e.target.selectionStart); }}
        onKeyDown={onKey}
        onClick={(e) => sync(value, (e.target as HTMLTextAreaElement).selectionStart)}
        onBlur={() => window.setTimeout(() => setAt(null), 120)}
      />
      {at && options.length > 0 && (
        <div className="bw-mention-pop" role="listbox" aria-label="点名一个 Bot">
          {groups.map((g) => (
            <div key={g.key} className="bw-mention-grp">
              <div className="bw-mention-grp-hd">{g.label}</div>
              {g.items.map((b) => {
                const i = options.indexOf(b);
                return (
                  <button key={b.id} type="button" role="option" aria-selected={i === idx}
                    className={"bw-mention-opt" + (i === idx ? " on" : "") + (b.ready ? "" : " off")}
                    onMouseDown={(e) => { e.preventDefault(); pick(b); }} onMouseEnter={() => setIdx(i)}>
                    <BotMark bot={b} id={b.id} size={20} />
                    <b>{b.label}</b>
                    <em>{!b.ready ? (b.problem || "用不了") : b.role || (b.persona ? `跑在 ${b.persona.engine_label}` : "")}</em>
                  </button>
                );
              })}
            </div>
          ))}
          <div className="bw-mention-ft">↑↓ 选择　Enter 点名　Esc 关闭</div>
        </div>
      )}
    </div>
  );
});

export default MentionInput;
