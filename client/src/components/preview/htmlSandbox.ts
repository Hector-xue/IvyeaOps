/**
 * HTML 预览的两档沙箱。
 *
 * 产物里的 HTML 是**智能体生成的、来路不完全可控的东西**，在自己的域上直接打开等于执行别人写的脚本。
 *
 * ## 静态（默认）
 * iframe `sandbox="allow-same-origin"`，**不给 allow-scripts**：脚本一行都跑不了。
 * ⚠️ 不能写成 `sandbox=""`：Chromium 不给不透明来源的 srcdoc 建子帧，结果是整片空白。
 * 再注入 CSP `default-src 'none'`：不联网 —— 一份报表不该因为被看了一眼就把「谁在什么时候看了」发给第三方。
 *
 * ## 运行（用户点了才开）
 * 图表、小工具要真跑起来（Claude 网页端 Artifacts 那样）。iframe `sandbox="allow-scripts"`，
 * **不给 allow-same-origin** → 文档是不透明来源：读不到 ops 的 Cookie、localStorage、父页面 DOM，
 * 发请求也带不上登录态。CSP 再收一道：
 * - 脚本 / 样式 / 字体只许内联和下面几家公共 CDN（图表库常从这里加载）；
 * - `connect-src 'none'`：不许 fetch / XHR / WebSocket 往外发数据；图片只许 data: / blob:。
 *
 * CSP 用 `<meta>` 注入到**文档最前面**（doctype 之后），先于内容里的任何脚本生效；内容自己再写
 * CSP 只会叠加（浏览器对多条策略取交集），不能放宽。
 */

export type HtmlMode = "static" | "run";

/** 运行档允许加载脚本库的 CDN。只放常见的公共库站点，别的一律不许。 */
export const RUN_CDNS = [
  "https://cdn.jsdelivr.net",
  "https://unpkg.com",
  "https://cdnjs.cloudflare.com",
  "https://cdn.plot.ly",
  "https://cdn.bootcdn.net",
  "https://lib.baomitu.com",
  "https://fastly.jsdelivr.net",
];

const STATIC_CSP = "default-src 'none'; img-src data: blob:; style-src 'unsafe-inline'; font-src data:";

const RUN_CSP = [
  "default-src 'none'",
  `script-src 'unsafe-inline' 'unsafe-eval' ${RUN_CDNS.join(" ")}`,
  `style-src 'unsafe-inline' ${RUN_CDNS.join(" ")}`,
  `font-src data: ${RUN_CDNS.join(" ")}`,
  "img-src data: blob:",
  "media-src data: blob:",
  "connect-src 'none'",
  "form-action 'none'",
].join("; ");

export function cspFor(mode: HtmlMode): string {
  return mode === "run" ? RUN_CSP : STATIC_CSP;
}

/** 把 CSP meta 插到文档最前面：有 doctype 就紧跟其后（插在 doctype 前会掉进怪异模式），没有就放开头。 */
export function sandboxDoc(html: string, mode: HtmlMode): string {
  const meta = `<meta http-equiv="Content-Security-Policy" content="${cspFor(mode)}">`;
  const m = /^\s*<!doctype[^>]*>/i.exec(html);
  if (m) return html.slice(0, m[0].length) + meta + html.slice(m[0].length);
  return meta + html;
}

/** iframe 的 sandbox 属性：静态档同源不给脚本，运行档给脚本不给同源 —— 两样**永远不同时给**。 */
export function sandboxAttr(mode: HtmlMode): string {
  return mode === "run" ? "allow-scripts" : "allow-same-origin";
}

/**
 * 在新标签里看（仍在沙箱里）：新开一个空白页，里面只放一个同样沙箱化的 iframe。
 * 不能用 blob: 地址直接打开 —— 我们页面造的 blob 和 ops 同源，脚本会拿到登录态。
 */
export function openHtmlInNewTab(html: string, mode: HtmlMode, title: string): boolean {
  const w = window.open("", "_blank");
  if (!w) return false;
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  w.document.open();
  w.document.write(
    `<!doctype html><meta charset="utf-8"><title>${esc(title)}</title>` +
      `<style>html,body{margin:0;height:100%}iframe{border:0;width:100%;height:100%;display:block}</style>` +
      `<iframe sandbox="${sandboxAttr(mode)}" srcdoc="${esc(sandboxDoc(html, mode))}"></iframe>`,
  );
  w.document.close();
  // 断开和本页的 opener 关系：沙箱本来就不许它导航别的窗口，这里再兜一层
  try {
    w.opener = null;
  } catch {
    /* ignore */
  }
  return true;
}
