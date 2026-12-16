/**
 * 登录页的朱墨装饰：一枚「常春藤印」、一句逐字浮现的标语（「行动随行」下面一笔朱砂自己画出来）、
 * 一张任务台示意卡（一句话打出来 → 三步依次打勾 → 等你确认，循环）。
 *
 * 只有朱墨主题显示（zhumo-login.css 里按 [data-family="zhumo"] 打开，其他主题 display: none），
 * 这里不认主题、不跑定时器：动效全在 CSS 里，系统开了「减少动态效果」就停在最终画面。
 * 纯装饰，读屏跳过；示意卡里的内容是示意，不对应任何真实店铺。
 */
import type { CSSProperties } from "react";
import { useId } from "react";

/** 白文印（朱底白字）。按传统从右往左读：右列「常春」、左列「藤印」。边缘做了一点磨损，像真盖上去的。 */
export function InkSeal({ className = "" }: { className?: string }) {
  const fid = "zm-seal-" + useId().replace(/:/g, "");
  return (
    <svg className={`ink-seal ${className}`} viewBox="0 0 100 100" aria-hidden focusable="false">
      <defs>
        <filter id={fid} x="-5%" y="-5%" width="110%" height="110%">
          <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="7" result="n" />
          <feDisplacementMap in="SourceGraphic" in2="n" scale="2.4" xChannelSelector="R" yChannelSelector="G" result="d" />
          <feComponentTransfer in="n" result="speck"><feFuncA type="discrete" tableValues="1 1 1 1 1 1 1 0 1 1" /></feComponentTransfer>
          <feComposite in="d" in2="speck" operator="in" />
        </filter>
      </defs>
      <g filter={`url(#${fid})`}>
        <rect x="4" y="4" width="92" height="92" rx="7" className="ink-seal-bg" />
        <rect x="10" y="10" width="80" height="80" rx="3" className="ink-seal-rule" />
        <g className="ink-seal-txt">
          <text x="70" y="47">常</text>
          <text x="70" y="83">春</text>
          <text x="30" y="47">藤</text>
          <text x="30" y="83">印</text>
        </g>
      </g>
    </svg>
  );
}

const LEAD = Array.from("意念所至，");
const STRONG = Array.from("行动随行");
const ASK = "帮我找出正在浪费钱的广告词";
const STEPS = ["读取近 30 天搜索词报告", "筛出零转化、高花费的词", "列好否定词，等你确认"];

const n = (i: number) => ({ "--i": i } as CSSProperties);

/** 品牌区的朱墨版：标语 + 任务台示意卡。放在 <aside className="login-art"> 里，和常春藤那组示意图并排，各显示各的。 */
export function InkStage() {
  return (
    <div className="ink-stage">
      <div className="ink-title">
        {LEAD.map((c, i) => <span key={i} style={n(i)}>{c}</span>)}
        <em>
          {STRONG.map((c, i) => <span key={i} style={n(LEAD.length + i)}>{c}</span>)}
          <svg className="ink-stroke" viewBox="0 0 300 24" preserveAspectRatio="none" aria-hidden focusable="false">
            <path d="M4 15 C 60 7, 120 19, 176 11 S 262 8, 296 13" pathLength={100} />
          </svg>
        </em>
      </div>
      <div className="ink-sub">说一句想做什么，剩下的交给它</div>

      <div className="ink-card">
        <div className="ink-card-hd"><i />任务台</div>
        <div className="ink-ask"><span className="ink-typed" style={{ "--n": Array.from(ASK).length } as CSSProperties}>{ASK}</span></div>
        <ol className="ink-steps">
          {STEPS.map((s, i) => (
            <li key={s} className={`s${i + 1}`}>
              <span className="ink-tick" />
              {s}
            </li>
          ))}
        </ol>
        <div className="ink-done"><b>3</b> 个否定词 · 待你批准</div>
      </div>
    </div>
  );
}
