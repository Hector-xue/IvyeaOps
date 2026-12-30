import { readPreference } from "./lib/devicePrefs";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
// 先调色板、后接线层：先有"门道有哪些颜色"，再有"ops 的哪个位置用哪一支"。
//
// **顺序在这里不是审美问题。** `:root` 和 `[data-theme=x]` 的特异性同为
// (0,1,0)，同一个属性谁后写谁赢 —— tokens 文件先引入，它里面的
// `[data-theme=mendao-*]{--ag-n900:…}` 就会被 workbench.css 里 `:root` 的
// 默认值盖掉（实测过：agents 的灰阶在门道主题下纹丝不动）。
// 所以 mendao-tokens.css 里一律写成 `:root[data-theme=…]`(0,2,0) 提权，
// 让它与引入顺序无关。这行注释是给下一个想调换顺序的人看的。
import "./styles/mendao-tokens.css";
import "./styles/lucent-tokens.css";
import "./styles/workbench.css";
// 形状层最后引入：它们靠 !important 压过一切，放最后只是让阅读顺序和生效顺序一致。
// 两张皮肤各自绑死在自己的主题上（data-skin=flat / quiet），互不相干，谁先谁后无所谓。
import "./styles/mendao-skin.css";
import "./styles/quiet-skin.css";
// 琉璃的增量层**必须排在 quiet-skin 之后**：两边选择器特异性完全相同
// （都是 0,1,1），谁覆盖谁只由顺序决定。调换的后果不是报错，是琉璃的
// 半径刻度、焦点环、卡片阴影全部静默失效，看起来"和静谧一模一样"。
import "./styles/lucent-skin.css";
// 视觉整理层（页标题 / 驾驶舱排版），排在所有皮肤之后。见 polish.css 顶部说明。
import "./styles/polish.css";
import "./styles/overhaul.css";
import "./styles/ds.css";
import "./styles/ds-craft.css";
import "./styles/selection.css";
import "./styles/insight.css";
// v4 常春藤精装层：只管 ivy-light，必须最后加载。见 refine.css 顶部说明与 ADR-0053。
import "./styles/refine.css";
// 朱墨（独立的一家，不借常春藤精装层）：调色板 + 全站外观，只认 [data-family="zhumo"]。见 zhumo-tokens.css 顶部。
import "./styles/zhumo-tokens.css";
import "./styles/zhumo-skin.css";
import "./styles/zhumo-login.css";
import "./styles/browser-tabs.css";
// 朱墨的页头卡片（整行一张白卡、标签透明）：要排在浏览器式标签后面
import "./styles/zhumo-head.css";
import "./styles/automation.css";
// Logo 跟主题配色（components/BrandLogo）
import "./styles/brand-logo.css";
// 产物预览（对话里的表格 / 网页 / 流程图，任务台和 Bot 的产出文件）
import "./styles/artifact-preview.css";
import "./styles/bots.css";
import "./styles/bots-flow.css";
import "./styles/bots-extras.css";
import "./styles/brain-providers.css";
import "./styles/console-rail-report.css";
import { applyAppearance } from "./lib/appearance";
import "./widgets";
import { DEFAULT_THEME, THEME_KEY, applyThemeAttrs, isThemeId, migrateTheme } from "./lib/themes";

// 系统标记：Windows 上字体要换系统字体才清楚（refine.css 的 html[data-os="win"]）。
// 必须在第一次渲染前写上，否则会先用 Inter 画一帧再跳字体。
{
  const ua = navigator.userAgent;
  const os = /Windows/i.test(ua) ? "win" : /Android/i.test(ua) ? "android" : /iPhone|iPad|iPod/i.test(ua) ? "ios" : /Mac OS X/i.test(ua) ? "mac" : "other";
  document.documentElement.setAttribute("data-os", os);
}

// 挂载前先把主题打上，避免先画错一帧再翻过来。
//
// 这里以前有一份**只列了 6 个主题**的 VALID_THEMES 硬编码副本，而 MainLayout
// 有 16 个：选了后 10 套中任意一套的用户，每次刷新都会先看到一下暗夜绿
// （校验失败 → 回落 dark），再被 MainLayout 的 useEffect 纠正回去。
// 现在两边都从 lib/themes 读，这类漂移不可能再发生。
// data-skin 也必须在这里同步写 —— 只写 data-theme 的话，门道主题会先按
// 圆角+背景画画一帧，再被 React 挂载后的 useEffect 抹平，肉眼能看见那一闪。
// 一次性迁移必须在读取之前跑：默认主题现在是「静谧·浅」（上一轮是「门道·浅」），
// 而老用户的 localStorage 里存着旧值，不迁的话他们永远看不到新默认。
// 迁移只在这台浏览器第一次跑到这行时发生一次，之后手动选的主题不会被碰。
const migrated = migrateTheme();
const saved = readPreference(THEME_KEY);
applyThemeAttrs(isThemeId(saved) ? saved : DEFAULT_THEME);
if (migrated) {
  // 提示交给 React 那边渲染（此刻还没挂载）。用全局标记而不是事件：
  // 事件在监听器注册之前发出去就丢了。值是换走的那套主题 id（提示里「换回某某」用）。
  (window as unknown as { __ivyeaThemeMigrated?: string }).__ivyeaThemeMigrated = migrated;
}

// Apply persisted appearance (user font override + global zoom) before mount,
// same reason as theme — avoid a flash of the wrong font/size.
applyAppearance();

// 安装提示要在打开设备中心之前接收。开发和验证台不注册生产通知 worker。
import "./features/companion/install";
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => { /* 注册不上只是不能装到桌面，不影响使用 */ });
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
