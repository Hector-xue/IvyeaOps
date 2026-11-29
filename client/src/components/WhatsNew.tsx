import type { ReactNode } from "react";
import AppDialog from "./AppDialog";

/**
 * 版本更新说明 —— 升级后第一次打开时弹一次，看过就不再弹。
 *
 * **为什么要有这个东西**：这一版把「领星 ERP」整个板块并进了运营驾驶舱。老用户
 * 第二天打开，侧边栏里那一项没了。重定向能保证书签不 404，却没法告诉一个正在找
 * 它的人"它搬到哪儿去了" —— 那个人只会得出"功能被删了"的结论。
 *
 * 三条设计约束：
 *
 * 1. **不可随手关闭**（`dismissible={false}`）。这是错过就不会再自己出现的东西，
 *    点背景误关一次，用户就永远看不到搬家通知了。必须点「知道了」。
 * 2. **全新安装不弹。** 一个从没见过老界面的人，"领星搬到驾驶舱了"是句废话，而
 *    开局先甩一个必须点掉的弹窗是很差的第一印象。判据是浏览器里有没有用过这个站
 *    的痕迹（见 `looksLikeReturningUser`）。
 * 3. **锚在公告 id 上，不锚在版本号上。** 版本号可能因为发布节奏调整而变（patch
 *    还是 minor 常常是最后才定的），锚在版本号上会导致要么重弹、要么漏弹。
 */

export type Release = {
  /** 公告 id。一经发布不要改 —— 它就是"看过没有"的那把钥匙。 */
  id: string;
  title: string;
  date: string;
  /** true = 只弹给管理员（讲的是管理员才看得到的板块）。 */
  adminOnly?: boolean;
  body: ReactNode;
};

/** 最新的排在最前。目前只弹最新这一条。 */
export const RELEASES: Release[] = [
  {
    id: "2026-11-reorganize",
    title: "板块整理了一遍",
    date: "2026-11-29",
    body: (
      <>
        <ul>
          <li>「运营驾驶舱」拆成两页：<b>市场看板</b>（看别人）和<b>我的店铺</b>（看自己，领星）。</li>
          <li>技能只在<b>能力市场</b>一处：运营商店、想法工坊、Skill Studio 都并了进去。</li>
          <li>资讯、头程比价下线；深度分析就在「分析工具」页里。</li>
          <li>新增：ASIN 详情页、收件箱、利润、库存，<kbd>Ctrl</kbd> + <kbd>K</kbd> 全局搜索。</li>
        </ul>
        <p className="wn-lead">老书签都会自动跳到新位置。</p>
      </>
    ),
  },
];

const LS_KEY = "ivyea-ops.whatsnew";

/**
 * 这个浏览器以前用过这个站吗？
 *
 * 用来把"升级上来的老用户"和"刚装好第一次打开"分开。判据是这个站自己写下的那些
 * 使用痕迹 —— 主题、上次停在哪个标签、看过哪些引导、领星板块的界面状态。
 * 任意一个存在，就说明这不是第一次打开。
 *
 * **宁可漏弹也不要误弹**：清过站点数据、换了浏览器的老用户会被当成新用户而错过这
 * 条通知，代价是他自己去驾驶舱里找一下；反过来给全新安装的人开局甩一个必须点掉的
 * 弹窗，代价是第一印象。
 */
function looksLikeReturningUser(): boolean {
  const marks = [
    "lingxing.ui.v1",          // 用过领星板块 —— 最精准的一个
    "ivyea-ops-home-tab",      // 用过驾驶舱
    "ivyea-ops.theme",         // 换过主题
    "ivyea-ops.shell",         // 切过外壳模式
    "ivyea-tour:/dashboard",   // 看过驾驶舱引导
    "ivyea-tour:/console",     // 看过任务台引导
  ];
  try {
    return marks.some((k) => localStorage.getItem(k) !== null);
  } catch {
    return false;   // 读不到 localStorage（隐私模式）→ 当作新用户，不打扰
  }
}

function readSeen(): string[] {
  try { return JSON.parse(localStorage.getItem(LS_KEY) || "[]"); } catch { return []; }
}

function markSeen(id: string): void {
  try {
    const seen = readSeen();
    if (!seen.includes(id)) localStorage.setItem(LS_KEY, JSON.stringify([...seen, id]));
  } catch { /* 写不进去就下次再弹，不影响使用 */ }
}

/**
 * 现在该弹哪一条？没有就返回 null。
 *
 * 全新安装时**不弹但要记成已读** —— 否则等他用一阵子、浏览器里有了痕迹之后，
 * 这条早就过时的搬家通知会突然冒出来。
 */
/** 发布超过这么多天的通知不再弹：三个月前的「搬家通知」对谁都没用了，只是挡路。 */
const RELEASE_TTL_DAYS = 30;

function expired(r: Release): boolean {
  const t = Date.parse(r.date);
  return Number.isFinite(t) && Date.now() - t > RELEASE_TTL_DAYS * 86400_000;
}

export function pendingRelease(isAdmin: boolean): Release | null {
  const seen = readSeen();
  const candidates = RELEASES.filter((r) => !seen.includes(r.id) && !expired(r) && (!r.adminOnly || isAdmin));
  if (candidates.length === 0) return null;
  if (!looksLikeReturningUser()) {
    for (const r of candidates) markSeen(r.id);
    return null;
  }
  return candidates[0];
}

export default function WhatsNew({ release, onClose }: { release: Release; onClose: () => void }) {
  const done = () => { markSeen(release.id); onClose(); };
  return (
    <AppDialog title={release.title} icon="✦" width={680} dismissible={false} onClose={done}>
      {/* 正文自己滚，按钮固定在下边 —— **这不是排版偏好，是能不能关掉的问题**：
          .app-dialog-body 是 overflow:hidden，正文一长就被直接切掉、滚都滚不动，
          而这个弹窗唯一的出口就是那个按钮。 */}
      <div className="wn">
        <div className="wn-scroll">
          <div className="wn-date">更新于 {release.date}</div>
          {release.body}
        </div>
        <div className="wn-actions">
          <button className="cp-btn primary" onClick={done}>知道了</button>
        </div>
      </div>
    </AppDialog>
  );
}
