import { useEffect } from "react";

const floating = ".ivyea-agent-fab,.fab-acc-item";
const controls = "button,a[href],input,select,textarea,label,summary,[role=button],[role=tab],[contenteditable=true],[data-fab-clear]";

// 手机顶栏右侧留空时，可以临时容纳整组浮标。弹窗和已有的页级操作优先。
function freeHeader(items: HTMLElement[]) {
  const bar = document.querySelector(".main > .topbar");
  if (!bar || bar.querySelector(".tb-slot > *")) return false;
  const bounds = bar.getBoundingClientRect();
  const width = items.reduce((sum, item) => sum + item.offsetWidth + 8, 8);
  if (bounds.height < 38 || width > bounds.width - 64) return false;
  for (let x = bounds.right - 12; x > bounds.right - width; x -= 20) {
    const behind = document.elementsFromPoint(x, 20).find(e => !e.closest(floating));
    if (!behind || !bar.contains(behind) || behind.closest(controls)) return false;
  }
  return true;
}

// 检测浮窗下面的可点区域。仅临时让出点击位置，保留拖动坐标和桌面布局。
export function useFabClearance() {
  useEffect(() => {
    let frame = 0;
    function check() {
      frame = 0;
      const items = Array.from(document.querySelectorAll<HTMLElement>(floating));
      const body = document.body;
      if (body.hasAttribute("data-fab-drag")) return;
      // 按住和打开小卡时不能切换锚点，否则松手会落在不同控件上。
      if (body.hasAttribute("data-fab-header") && items.some(el => el.matches(":active") || el.querySelector(".qfab.on"))) return;
      body.removeAttribute("data-fab-header");
      if (!items.length || items.some(el => el.matches(".is-hidden"))) return;
      const blocked = new Set<HTMLElement>();
      let nearTopRight = false;
      for (const el of items) {
        const r = el.getBoundingClientRect();
        if (r.top <= 48 && r.right >= window.innerWidth - 20) nearTopRight = true;
        let overlap = false;
        if (!el.matches(":active,:focus-visible") && !el.querySelector(".qfab.on,:focus-visible")) {
          for (const x of [0.5,0.14,0.86]) {
            for (const y of [0.5,0.14,0.86]) {
              const stack = document.elementsFromPoint(r.left+r.width*x, r.top+r.height*y);
              const behind = stack.find(e=>!e.closest(floating));
              if (behind?.closest(controls)) { overlap=true; break; }
            }
            if (overlap) break;
          }
        }
        if (overlap) blocked.add(el);
      }
      const dock = window.innerWidth <= 640 && (nearTopRight || blocked.size > 0) &&
        freeHeader(items);
      body.toggleAttribute("data-fab-header", dock);
      for (const item of items) item.toggleAttribute("data-yield-control", !dock && blocked.has(item));
    }
    const schedule = () => { if (!frame) frame=requestAnimationFrame(check); };
    const observer = new MutationObserver(schedule);
    const size = new ResizeObserver(schedule);
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["style","class","open"]});
    size.observe(document.body);
    schedule();
    const events = ["scroll","resize","pointerup","pointercancel","transitionend","animationend","load"];
    events.forEach(e=>window.addEventListener(e,schedule,true));
    return ()=>{
      events.forEach(e=>window.removeEventListener(e,schedule,true));
      observer.disconnect();size.disconnect();cancelAnimationFrame(frame);
      document.body.removeAttribute("data-fab-header");
      document.querySelectorAll(floating).forEach(el=>el.removeAttribute("data-yield-control"));
    };
  },[]);
}
