// IvyeaOps 的 service worker（ADR-0081）负责安装和本机通知点击，不缓存任何内容。
// 接口和页面一律走网络 —— 缓存了 index.html 会让发版后用户一直看到旧页面（我们吃过这个亏，
// 所以服务端对 index.html 发的是 no-store）。离线时浏览器照常报断网。
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

// 只接收本机生成的随机票号。由已登录的页面在当前账号下取回站内路径，绝不执行通知载荷提供的 URL。
self.addEventListener("notificationclick", event => {
  event.notification.close();
  const ticket = event.notification.data?.ticket;
  const valid = typeof ticket === "string" && /^\d{1,10}(?:-\d{1,10}){3}$/.test(ticket);
  const path = valid ? "/inbox?opsNotice=" + ticket : "/inbox";
  event.waitUntil(self.clients.openWindow(path));
});
