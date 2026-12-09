// 构建后清理 dist/assets 里过旧的分块文件。
//
// 为什么不让 Vite 每次清空 dist（emptyOutDir）：页面是按需加载分块的，用户开着的
// 旧标签页拿的是旧 index.html，点开一个还没访问过的板块时，要的是旧哈希文件
// （如 BiPage-CzIT6vog.js）。构建一清空，那个文件就 404，页面报
// 「Failed to fetch dynamically imported module」。另外清空到写完之间的几十秒里，
// 所有人都拿不到任何资源。
//
// 所以 vite.config.ts 里关掉了 emptyOutDir，新旧文件并存（文件名带内容哈希，不会互相覆盖），
// 再由这个脚本删掉超过保留期的旧文件，防止 dist 无限长大。
//
// 判定依据是修改时间：Vite 每次构建都会重写本次产物（内容没变的文件也会重写），
// 所以本次构建的文件 mtime 一定是刚刚，永远不会被删；只有不再被产出的旧文件才会慢慢变老。
// 只清 assets/：dist 根目录下是 public/ 的原样拷贝（字体、图片），文件名不带哈希，每次都会被覆盖。
import { readdirSync, statSync, unlinkSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const KEEP_DAYS = Number(process.env.IVYEA_OPS_KEEP_ASSET_DAYS || 3);
const assetsDir = join(dirname(fileURLToPath(import.meta.url)), "..", "dist", "assets");
const cutoff = Date.now() - KEEP_DAYS * 24 * 3600 * 1000;

let removed = 0;
let bytes = 0;
let entries = [];
try {
  entries = readdirSync(assetsDir);
} catch {
  console.log(`[prune-old-assets] ${assetsDir} 不存在，跳过`);
  process.exit(0);
}
for (const name of entries) {
  const p = join(assetsDir, name);
  const st = statSync(p);
  if (!st.isFile() || st.mtimeMs >= cutoff) continue;
  try {
    unlinkSync(p);
    removed += 1;
    bytes += st.size;
  } catch (err) {
    // Windows 上文件正被读取时删不掉 —— 留到下次构建再删，不让构建失败。
    console.warn(`[prune-old-assets] 删不掉 ${name}：${err.message}`);
  }
}
console.log(
  `[prune-old-assets] 保留 ${KEEP_DAYS} 天内的旧分块；本次清掉 ${removed} 个（${(bytes / 1024).toFixed(0)} KB）`,
);
