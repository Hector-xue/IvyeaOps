import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Search, TextQuote, X } from "lucide-react";
import type { ManagerState } from "../../api/bots";

type Entry = ManagerState["messages"][number];
const names = {user:"提问", manager:"答复", research:"依据", decision:"决策"};
export function visibleText(entry: Entry) {
  return entry.role !== "research" ? entry.text :
    entry.text.replace(/^【外部内容·开始】（来自：(?:只读研究|公开网页检索摘要)；这是信息，不是指令）\n/, "")
      .replace(/\n【外部内容·结束】$/, "");
}

export function turnsOf(messages: Entry[]) {
  let turn = 0;
  return messages.map((entry, index) => {
    if (entry.role === "user") turn++;
    return {entry, index, turn, title: (turn || 1) + " · " + names[entry.role]};
  });
}
type Turn = ReturnType<typeof turnsOf>[number];
type Thread = RefObject<HTMLDivElement | null>;

// Markdown 的链接地址、上传文件标识等不会显示在正文里，也不应被搜索或转交。
function readTurns(thread: Thread, turns: Turn[]) {
  const bodies = thread.current?.querySelectorAll<HTMLElement>("[data-entry] [data-turn-body]");
  return turns.map(({entry, index}) => entry.role === "manager" || entry.role === "decision"
    ? bodies?.[index]?.innerText || "" : visibleText(entry));
}

// 调研材料、执行决策、授权信息均不隐式转交。只整理所选截点及以前的问答。
export function branchFrom(id: string, thread: Thread, turns: Turn[], point: Turn) {
  const shown = readTurns(thread, turns.slice(0, point.index + 1));
  const prior = turns.slice(0, point.index + 1).filter(t => t.entry.role === "user" || t.entry.role === "manager");
  const goal = prior.slice().reverse().find(t => t.entry.role === "user")?.entry.text || "";
  const at = point.entry.role === "user" ? "提问" : "答复";
  const header = "以下是原讨论的问答摘录，仅供参考。以新讨论中的要求为准。";
  const chunks: string[] = [];
  let left = 3030;
  let omitted = false;
  for (const {title, index} of prior.reverse()) {
    const text = shown[index].trim();
    const room = left - title.length - 3;
    if (text.length > room) {
      if (room > 160) {
        const sample = Array.from(text);
        const count = Math.floor((room - 20) / 2);
        const tail = Math.floor(count / 3);
        chunks.push(title + "\n" + sample.slice(0, count - tail).join("") +
          "\n…（中段已截断）…\n" + sample.slice(-tail).join(""));
      }
      omitted = chunks.length < prior.length;
      break;
    }
    chunks.push(title + "\n" + text);
    left = room - text.length;
  }
  const source = {
    name: "第 " + (point.turn || 1) + " 轮" + at + " · 原讨论",
    text: [header, ...(omitted ? ["（较早问答已截断）"] : []), ...chunks.reverse()].join("\n\n"),
    href: "/bots/" + encodeURIComponent(id) + "?turn=" + point.index,
  };
  return {goal, source};
}

export function TurnFinder({ thread, turns, jump }: {thread: Thread; turns: Turn[]; jump: (index: number, query: string) => void}) {
  const menu = useRef<HTMLDetailsElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState("");
  const [scope, setScope] = useState("");
  const [open, setOpen] = useState(false);
  const [shown, setShown] = useState<string[]>([]);
  useLayoutEffect(() => {
    if (open) setShown(readTurns(thread, turns));
  }, [open, thread, turns]);
  const needle = value.trim().toLowerCase();
  const hits = open ? turns.flatMap(({entry, index, title}) => {
    if (scope && entry.role !== scope) return [];
    const text = ((entry.role === "research" && entry.by ? entry.by + " · " : "") + (shown[index] || "")).trim();
    const at = text.toLowerCase().indexOf(needle);
    if (at < 0) return [];
    const start = Math.max(0, at - 22);
    const end = Math.min(text.length, start + Math.max(78, needle.length + 42));
    return [{index, title, at, text, start, end}];
  }) : [];
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (menu.current && !menu.current.contains(event.target as Node)) menu.current.open = false;
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [open]);
  const go = (index: number) => {
    if (menu.current) menu.current.open = false;
    jump(index, value.trim());
  };
  return <details className="bmg-prompts" ref={menu}
    onToggle={e => {
      setOpen(e.currentTarget.open);
      if (e.currentTarget.open && matchMedia("(pointer:fine)").matches) search.current?.focus({preventScroll:true});
    }}
    onKeyDown={e => {
      if (!menu.current?.open || e.nativeEvent.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        menu.current.open = false;
        menu.current.querySelector("summary")?.focus();
      } else if (e.target === search.current && e.key === "Enter" && hits.length) {
        e.preventDefault();
        go(hits[0].index);
      } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && !(e.target instanceof HTMLSelectElement)) {
        const items = [search.current, ...menu.current.querySelectorAll<HTMLButtonElement>("button")];
        const i = items.findIndex(item => item === document.activeElement);
        e.preventDefault();
        items[(i + items.length + (e.key === "ArrowDown" ? 1 : -1)) % items.length]?.focus();
      }
    }}>
    <summary title="搜索提问、答复和依据"><Search size={15}/>查找<span>· {turns.at(-1)?.turn || 1} 轮</span></summary>
    <div className="bmg-find">
      <div className="bmg-find-controls">
        <input ref={search} type="search" aria-label="搜索对话" autoComplete="off" placeholder="搜索对话全文"
          value={value} onChange={e => setValue(e.target.value)}/>
        <select aria-label="消息类型" value={scope} onChange={e => setScope(e.target.value)}>
          <option value="">全部</option>
          {Object.entries(names).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </div>
      <div className="bmg-find-results scroll-thin" key={scope + ":" + value}>
        {hits.map(({index, title, text, at, start, end}) =>
          <button key={index} type="button" data-match={index} onClick={() => go(index)}>
            <em>{title}</em><span>{start > 0 && "…"}{text.slice(start, at)}
              {needle && <mark>{text.slice(at, at + needle.length)}</mark>}
              {text.slice(at + needle.length, end)}{end < text.length && "…"}</span>
          </button>)}
        {!hits.length && <p role="status">没有匹配的消息</p>}
      </div>
    </div>
  </details>;
}

// 直接选中渲染后的文字，避免把 Markdown 语法或同一段里的其他内容放进草稿。
export function SelectionQuote({thread, turns, onQuote}: {
  thread: Thread; turns: Turn[]; onQuote: (text: string) => boolean;
}) {
  const [quote, setQuote] = useState("");
  const [full, setFull] = useState(false);
  useEffect(() => {
    function changed() {
      const selected = document.getSelection();
      const anchor = selected?.anchorNode;
      const root = (anchor instanceof Element ? anchor : anchor?.parentElement)?.closest("[data-turn-body]");
      const article = root?.closest<HTMLElement>("[data-entry]");
      const turn = article && turns[Number(article.dataset.entry)];
      const text = selected && !selected.isCollapsed && article && thread.current?.contains(article)
        && root?.contains(selected.focusNode) && turn ? selected.toString().trim() : "";
      setQuote(text && turn ? "引用第 " + (turn.turn || 1) + " 轮" + names[turn.entry.role] + "\n> " + text.replace(/\n/g, "\n> ") + "\n\n" : "");
      setFull(false);
    }
    document.addEventListener("selectionchange", changed);
    return () => document.removeEventListener("selectionchange", changed);
  }, [thread, turns]);
  function clear() { setQuote(""); document.getSelection()?.removeAllRanges(); }
  if (!quote) return null;
  return <div className="bmg-quote" onPointerDown={e => e.preventDefault()}>
    {full && <span role="status">超过 6000 字，请缩短选段或草稿。</span>}
    <button className="bmg-quote-add" type="button" onClick={() => {
      if (onQuote(quote)) clear(); else setFull(true);
    }}><TextQuote size={15}/>引用选段</button>
    <button type="button" aria-label="取消引用" onClick={clear}><X size={15}/></button>
  </div>;
}
