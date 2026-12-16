// IvyeaOps 的 service worker（ADR-0081）：只为「能装到手机桌面」，**不缓存任何东西**。
// 接口和页面一律走网络 —— 缓存了 index.html 会让发版后用户一直看到旧页面（我们吃过这个亏，
// 所以服务端对 index.html 发的是 no-store）。离线时浏览器照常报断网。
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
