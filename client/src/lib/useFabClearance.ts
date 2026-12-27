import { useEffect } from "react";

const floating = ".ivyea-agent-fab,.fab-acc-item";
const controls = "button,a[href],input,select,textarea,label,summary,[role=button],[role=tab],[contenteditable=true],[data-fab-clear]";

// 检测浮窗下面的可点区域。仅临时让出点击位置，保留拖动坐标和桌面布局。
export function useFabClearance() {
  useEffect(() => {
    let frame = 0;
    function check() {
      frame = 0;
      document.querySelectorAll<HTMLElement>(floating).forEach(el => {
        let overlap = false;
        if (!el.matches(":active,:focus-visible") && !el.querySelector(".qfab.on,:focus-visible")) {
          const r = el.getBoundingClientRect();
          for (const x of [0.5,0.14,0.86]) {
            for (const y of [0.5,0.14,0.86]) {
              const stack = document.elementsFromPoint(r.left+r.width*x, r.top+r.height*y);
              const behind = stack.find(e=>!e.closest(floating));
              if (behind?.closest(controls)) { overlap=true; break; }
            }
            if (overlap) break;
          }
        }
        el.toggleAttribute("data-yield-control",overlap);
      });
    }
    const schedule = () => { if (!frame) frame=requestAnimationFrame(check); };
    const observer = new MutationObserver(schedule);
    const size = new ResizeObserver(schedule);
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["style","class","open"]});
    size.observe(document.body);
    schedule();
    const events = ["scroll","resize","pointerup","transitionend","animationend","load"];
    events.forEach(e=>window.addEventListener(e,schedule,true));
    return ()=>{
      events.forEach(e=>window.removeEventListener(e,schedule,true));
      observer.disconnect();size.disconnect();cancelAnimationFrame(frame);
      document.querySelectorAll(floating).forEach(el=>el.removeAttribute("data-yield-control"));
    };
  },[]);
}
