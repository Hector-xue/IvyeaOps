# 0061 分块加载失败自愈 + 静态资源压缩/强缓存；构建不再清空 dist

日期：2026-12-08

## 背景
ops.ivyea.com（机房在海外、从国内访问）经常整页报「页面渲染出错：Failed to fetch dynamically
imported module …」，页面、尤其登录页加载慢。11 月以来前端上报了 12 起，查日志分成两类：

- **发版后旧标签页**：12-08 08:17 发版，08:19 用户点开 BiPage，要的是旧哈希文件 `BiPage-CzIT6vog.js`，
  已被构建清掉 → 404。根因是 Vite 默认 `emptyOutDir`，构建时清空 dist。
- **跨境丢包**：12-08 17:08 的 `Terminal-VtHNUjuF.js` 文件一直在，服务端 17:06 已 200 发出，浏览器却没收到。
  日志里还有手机端 7 秒后放弃（499）的记录。

而错误页的「重试」对这类错误永远无效：React.lazy 会把失败的 import 结果缓存死，reset 后立刻再抛。

加载慢的原因：nginx 没开 gzip（首屏 JS+CSS 1.34MB 原样跨境）；`/assets/*` 没有缓存头，每次打开都要逐个
304 往返；默认主题完全盖住背景画，但首屏 CSS 先于 JS 生效、那时还没有 data-skin，浏览器照样下载这张
2.2MB 的 PNG（日志里一次 5.7 秒）。

## 决策
1. **lazyRetry**（`client/src/lib/lazyRetry.ts`）替代全部 React.lazy：分块错误先原地重试一次，再整页刷新一次
   （sessionStorage 记时间，20 秒内不重复，防真断网时无限刷新）。错误边界识别分块错误，按钮改「刷新页面」。
2. **构建不清空 dist**（`emptyOutDir: false`），新旧分块并存；`scripts/prune-old-assets.mjs` 在构建后删 3 天前
   的旧文件（按 mtime；Vite 每次重写本次全部产物，实测本次产物 mtime 全部刷新）。
3. **`/assets/*` 强缓存**：后端 `_HashedAssets` 给 200/304 加 `max-age=31536000, immutable`，404 不加。
   放在后端而不是 nginx，Windows/自部署的用户也受益。
4. **nginx gzip**：生产配置和 `deploy/nginx` 模板都开，`gzip_types` 只列静态资源和 JSON，**故意不含
   text/event-stream**（gzip 会把流式输出攒住）。
5. **背景画反过来挂**：只有 `html[data-skin="classic"]` 才挂图，并换成 WebP（2.2MB → 160KB）。

## 理由
- 否掉「只靠刷新、不改构建」：旧标签页每次发版都要撞一次错误再刷新，体验仍差；保留旧文件后旧页面能继续用。
- 否掉在 import 里加时间戳绕缓存：编译后的 import 路径是静态的，改不了；而且整页刷新代价很小
  （index.html 不缓存，其余都强缓存）。
- 实测 Chrome 会缓存同一页面里失败的模块请求，原地重试不会真的发请求，所以只留一次、间隔 600ms，
  给不缓存失败的浏览器用。

## 后果
- 首次打开登录页从约 3.6MB 降到 488KB（无头 Chrome 实测）；再次打开只拉 index.html。
- dist/assets 会留最近 3 天的旧文件（每版约 5MB），可用 `IVYEA_OPS_KEEP_ASSET_DAYS` 调。
- 新写按需加载必须用 lazyRetry，守卫测试 `test_frontend_delivery.py` 会拦直接用 React.lazy 的代码。
- 根本的跨境延迟没变：机房在海外，网络抖动仍会发生，只是现在会自动恢复。
