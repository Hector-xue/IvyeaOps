import { createContext, useContext, useEffect, useState } from "react";
import { lazyRetry } from "./lib/lazyRetry";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import MainLayout from "./layouts/MainLayout";
import ErrorBoundary from "./components/ErrorBoundary";
import { ConfirmProvider } from "./components/ConfirmDialog";
import AutoFixProvider from "./components/AutoFixProvider";
import Login from "./pages/Login";
import NotFound from "./pages/NotFound";
import Home, { Store } from "./pages/workbench/Home";
import Setup from "./pages/Setup";
// Workbench boards are lazy-loaded (each becomes its own chunk fetched on first
// navigation), so the initial bundle no longer ships every board up front. The
// Suspense boundary lives in MainLayout (around <Outlet/> and the persistent /
// keep-alive boards). Home / Login / NotFound / Setup stay eager (shell).
const Tools = lazyRetry(() => import("./pages/workbench/Tools"));
const BotsHome = lazyRetry(() => import("./pages/bots/BotsHome"));
const MissionPage = lazyRetry(() => import("./pages/bots/MissionPage"));
const Terminal = lazyRetry(() => import("./pages/workbench/Terminal"));
const ServerMonitor = lazyRetry(() => import("./pages/workbench/ServerMonitor"));
const Brain = lazyRetry(() => import("./pages/workbench/Brain"));
const ListingWorkbench = lazyRetry(() => import("./pages/workbench/listing/ListingWorkbench"));
const Agents = lazyRetry(() => import("./pages/workbench/Agents"));
const Shopping = lazyRetry(() => import("./pages/workbench/shopping/Shopping"));
const Market = lazyRetry(() => import("./pages/workbench/Market"));
const Playbook = lazyRetry(() => import("./pages/workbench/Playbook"));
const KeywordStrategy = lazyRetry(() => import("./pages/workbench/KeywordStrategy"));
const HubSettings = lazyRetry(() => import("./pages/workbench/HubSettings"));
const WarehousePage = lazyRetry(() => import("./pages/workbench/WarehousePage"));
const Users = lazyRetry(() => import("./pages/workbench/Users"));
const ImageTranslate = lazyRetry(() => import("./pages/workbench/ImageTranslate"));
const LingXingRedirect = lazyRetry(() => import("./pages/workbench/LingXingRedirect"));
const Console = lazyRetry(() => import("./pages/workbench/Console"));
const Capabilities = lazyRetry(() => import("./pages/workbench/Capabilities"));
const Approvals = lazyRetry(() => import("./pages/workbench/Approvals"));
const Automation = lazyRetry(() => import("./pages/workbench/Automation"));
const AsinDetail = lazyRetry(() => import("./pages/workbench/AsinDetail"));
import { companionLogin } from "./features/companion/login";
const Devices = lazyRetry(() => import("./features/companion/Devices"));
const Inbox = lazyRetry(() => import("./pages/workbench/Inbox"));
const BiPage = lazyRetry(() => import("./pages/workbench/bi/BiPage"));
import { BOARDS, canSee, landingPath } from "./lib/navRegistry";
import { me } from "./api/client";
import { watchContext } from "./api/sessionContext";
import { getSetupStatus, type SetupChecks } from "./api/setup";

// ---------------------------------------------------------------------------
// Auth context — exposes the current user's role to all pages / the layout.
// ---------------------------------------------------------------------------

export type Role = "admin" | "user";
const AuthCtx = createContext<{ locked?:boolean; role: Role; username: string; permissions: string[] }>({ role: "user", username: "", permissions: [] });
export const useAuth = () => useContext(AuthCtx);

// ---------------------------------------------------------------------------
// Auth guard — also checks whether the first-run wizard is needed (admin only).
// ---------------------------------------------------------------------------

type AuthState = "loading" | "setup" | "ok" | "no" | "offline";

/**
 * 校验登录态失败时，只有服务端**明确说**未登录（401/403）才算「没登录」。
 *
 * 以前任何失败都直接跳登录页：网络抖一下、服务重启那几秒 nginx 回 502，用户的会话
 * 明明还有效，刷新一下就被踢回登录页，还以为是被登出了。现在网络错误和 5xx 先重试
 * （间隔 1/2/3/4 秒，覆盖一次服务重启），仍失败就显示「暂时连不上服务器」并继续
 * 每 5 秒自动重试，恢复后直接进入，不需要重新登录。
 */
const AUTH_RETRY_DELAYS = [1000, 2000, 3000, 4000];

function isAuthRejection(err: unknown): boolean {
  const status = (err as { response?: { status?: number } })?.response?.status;
  return status === 401 || status === 403;
}

function RequireAuth({ children }: { children: JSX.Element }) {
  const {pathname} = useLocation();
  const [state, setState] = useState<AuthState>("loading");
  const [setupChecks, setSetupChecks] = useState<SetupChecks | null>(null);
  const [auth, setAuth] = useState<{ role: Role; username: string; permissions: string[] }>({ role: "user", username: "", permissions: [] });

  const [attempt, setAttempt] = useState(0);
  const [changed, setChanged] = useState(false);
  // 后台窗口恢复时先核对登录标记，离线时只隐藏，不卸载草稿。
  const [locked, setLocked] = useState<boolean | null>(null);
  useEffect(() => watchContext(() => setChanged(true), setLocked), []);

  useEffect(() => {
    let cancelled = false;
    const meWithRetry = async () => {
      for (let i = 0; ; i += 1) {
        try {
          return await me();
        } catch (err) {
          if (isAuthRejection(err) || i >= AUTH_RETRY_DELAYS.length || cancelled) throw err;
          await new Promise((r) => setTimeout(r, AUTH_RETRY_DELAYS[i]));
        }
      }
    };
    meWithRetry()
      .then(async (u) => {
        if (cancelled) return;
        setAuth({ role: u.role, username: u.username, permissions: u.permissions || [] });
        // First-run wizard is admin-only; registered users skip it.
        if (u.role !== "admin") {
          setState("ok");
          return;
        }
        try {
          const s = await getSetupStatus();
          if (s.needs_setup) {
            setSetupChecks(s.checks);
            setState("setup");
          } else {
            setState("ok");
          }
        } catch {
          setState("ok");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setState(isAuthRejection(err) ? "no" : "offline");
      });
    return () => { cancelled = true; };
  }, [attempt]);

  // 连不上时每 5 秒自己再试一次，恢复后无感进入。
  useEffect(() => {
    if (state !== "offline") return;
    const t = setTimeout(() => setAttempt((n) => n + 1), 5000);
    return () => clearTimeout(t);
  }, [state, attempt]);

  if (changed) return <div role="alert" style={{ padding: 32 }}>
    登录状态已变化，已关闭原账号的视图。未确认的内容不会转存到新账号。
    <button className="tbtn" onClick={() => window.location.reload()}>重新载入</button>
  </div>;
  if (state === "loading") {
    return (
      <div
        style={{
          display: "grid",
          placeItems: "center",
          height: "100%",
          background: "var(--bg)",
          color: "var(--t3)",
          fontSize: 11,
          letterSpacing: ".1em",
        }}
      >
        <span>
          <span className="spin" style={{ marginRight: 8 }} />
          正在验证登录…
        </span>
      </div>
    );
  }
  if (state === "no") return <Navigate to={companionLogin()} replace />;
  if (state === "offline") {
    return (
      <div style={{ display: "grid", placeItems: "center", height: "100%", background: "var(--bg)", padding: 24 }}>
        <div style={{ textAlign: "center", maxWidth: 360 }}>
          <div style={{ fontSize: 16, fontWeight: 600, color: "var(--t)", marginBottom: 8 }}>暂时连不上服务器</div>
          <div style={{ fontSize: 13, color: "var(--t3)", lineHeight: 1.7, marginBottom: 16 }}>
            可能是网络波动，或服务正在重启。你的登录状态没有丢失，恢复后会自动进入。
          </div>
          <button className="tbtn" onClick={() => { setState("loading"); setAttempt((n) => n + 1); }}>立即重试</button>
        </div>
      </div>
    );
  }
  if (state === "setup" && setupChecks) return <Setup checks={setupChecks} />;
  const visibility={isAdmin:auth.role==="admin",permissions:auth.permissions};
  const root="/"+pathname.split("/")[1];
  const board=BOARDS.find(b=>(b.path||b.to)===root);
  if ((board && !canSee(board,visibility)) ||
      (!visibility.isAdmin && ["/users","/hub-settings"].includes(root))) {
    return <Navigate to="/dashboard" replace />;
  }
  return (
    <AuthCtx.Provider value={{...auth, locked: locked !== null}}>
      {locked !== null && <div role="status" style={{ padding: 32 }}>
        {locked ? "暂时无法核对登录状态，已隐藏原窗口内容。请保持此页打开。" : "正在核对登录状态…"}
        {locked && <button className="tbtn" onClick={() => window.dispatchEvent(new Event("online"))}>重新核对</button>}
      </div>}
      <div style={{ display: locked === null ? "contents" : "none" }}>
        <AutoFixProvider>{children}</AutoFixProvider>
      </div>
    </AuthCtx.Provider>
  );
}


/**
 * `/skill-hub` → 能力市场的「技能」标签。
 *
 * 老的三个标签（tools / create / manage）平移成新的分段（run / create / manage），
 * `?tool=` 深链原样带过去 —— 那是「运行」里定位到某个具体工具用的。
 */
function SkillHubRedirect() {
  const { search } = useLocation();
  const from = new URLSearchParams(search);
  const seg = { tools: "run", create: "create", manage: "manage" }[from.get("tab") || ""] || "run";
  const to = new URLSearchParams({ tab: "skills", seg });
  const tool = from.get("tool");
  if (tool) to.set("tool", tool);
  return <Navigate to={`/capabilities?${to}`} replace />;
}

/** `/skill/...` → 能力市场「技能 → 管理」。browse 的 ?name= 原样带过去。 */
function SchedulesRedirect() {
  const { search } = useLocation();
  const task = new URLSearchParams(search).get("task");
  return <Navigate to={task ? `/automation?step=${encodeURIComponent("task:" + task)}` : "/automation"} replace />;
}

function SkillStudioRedirect() {
  const { pathname, search } = useLocation();
  const from = new URLSearchParams(search);
  const sub = pathname.replace(/^\/skill\/?/, "").split("/")[0];
  if (sub === "market") return <Navigate to="/capabilities?tab=community" replace />;
  const to = new URLSearchParams({ tab: "skills", seg: "manage" });
  if (sub === "trash") to.set("sub", "trash");
  if (sub === "settings") to.set("sub", "settings");
  const name = from.get("name");
  if (name) to.set("name", name);
  return <Navigate to={`/capabilities?${to}`} replace />;
}

/** `/skill-tools?tool=x` → 能力市场「技能 → 运行」并定位到 x。 */
function SkillToolsRedirect() {
  const { search } = useLocation();
  const to = new URLSearchParams({ tab: "skills", seg: "run" });
  const tool = new URLSearchParams(search).get("tool");
  if (tool) to.set("tool", tool);
  return <Navigate to={`/capabilities?${to}`} replace />;
}

export default function App() {
  return (
    <BrowserRouter>
      <ConfirmProvider>
      <ErrorBoundary>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route
            path="/"
            element={
              <RequireAuth>
                <MainLayout />
              </RequireAuth>
            }
          >
            {/* "/" 只做落地分流：新外壳去任务台，经典外壳照旧进运营驾驶舱。
                驾驶舱本身搬到 /dashboard，两套外壳都能稳定链过去，老书签落到
                "/" 也还是会被送到该去的地方。 */}
            <Route index element={<Navigate to={landingPath()} replace />} />
            <Route path="console" element={<Console />} />
            <Route path="bots" element={<BotsHome />} />
            <Route path="bots/:id" element={<MissionPage />} />
            <Route path="capabilities" element={<Capabilities />} />
            <Route path="approvals" element={<Approvals />} />
            {/* 社区市场已并入「能力市场」的第一个 tab。这条老路径保留，
                指过去即可 —— 已经发出去的链接不该 404。 */}
            <Route path="community-market"
                   element={<Navigate to="/capabilities?tab=community" replace />} />
            <Route path="automation" element={<Automation />} />
            {/* 「定时任务」升级成了「自动化」。老链接（收件箱里的、书签里的）带着 ?task= 过来，
                落到对应的环节上。 */}
            <Route path="schedules" element={<SchedulesRedirect />} />
            <Route path="dashboard" element={<Home />} />
            <Route path="store" element={<Store />} />
            <Route path="warehouse" element={<WarehousePage />} />
            <Route path="asin/:asin" element={<AsinDetail />} />
            <Route path="inbox" element={<Inbox />} />
            <Route path="devices" element={<Devices />} />
            <Route path="bi" element={<BiPage />} />
            <Route path="tools" element={<Tools />} />
            {/* Skill Studio 已并入能力市场「技能 → 管理」：同一批技能在两处各列一遍，
                还各带一个「社区市场」。老深链按子路径落到对应位置。 */}
            <Route path="skill/*" element={<SkillStudioRedirect />} />
            <Route path="terminal" element={<Terminal />} />
            <Route path="servmon" element={<ServerMonitor />} />
            {/* 资讯 / 头程比价已下线（90 天几乎无人使用，资讯 08-27 后再没更新）。
                老书签不 404，送回驾驶舱。 */}
            <Route path="news" element={<Navigate to="/dashboard" replace />} />
            <Route path="brain" element={<Brain />} />
            <Route path="agents" element={<Agents />} />
            <Route path="listing" element={<ListingWorkbench />} />
            <Route path="freight" element={<Navigate to="/dashboard" replace />} />
            <Route path="market" element={<Market />} />
            <Route path="shopping" element={<Shopping />} />
            <Route path="playbook" element={<Playbook />} />
            <Route path="keywords" element={<KeywordStrategy />} />
            <Route path="users" element={<Users />} />
            {/* AI 问答 / AI 生图已并入任务台：问答就是任务台不带工具的那一档，
                作图由任务台的 image_generate 工具直接调同一条链路。老书签和老会话
                链接不能 404，一律接回任务台。 */}
            <Route path="assistant" element={<Navigate to="/console" replace />} />
            <Route path="imagegen" element={<Navigate to="/console" replace />} />
            <Route path="image-translate" element={<ImageTranslate />} />
            {/* 想法工坊 = 能力市场「技能 → 创建」；运营商店 = 「技能 → 运行」。
                独立页面下线，?tool= 深链照样带过去。 */}
            <Route path="idea-skill" element={<Navigate to="/capabilities?tab=skills&seg=create" replace />} />
            <Route path="skill-tools" element={<SkillToolsRedirect />} />
            {/* Skill 中心已并入能力市场：同一批技能以前被列了三遍（这一页只读卡片、
                Skill 中心的运行列表、Skill 中心的文件管理），还分在两个板块里。
                老书签和老深链都不能 404 —— ?tab=create 要平移成 ?tab=skills&seg=create。 */}
            <Route path="skill-hub" element={<SkillHubRedirect />} />
            {/* 深度分析六张卡本来就是「分析工具」页下半截，单独一页是重复。 */}
            <Route path="deep-analysis" element={<Navigate to="/tools" replace />} />
            {/* 领星 ERP 已并入运营驾驶舱（市场侧 5 个 tab + 自家店铺 4 个 tab，
                数据浏览/审计/配置进了齿轮对话框）。老书签带着 ?tab= 进来，要按
                映射表落到对应的位置 —— 直接 Navigate 会把 query 丢掉。 */}
            <Route path="lingxing" element={<LingXingRedirect />} />
            <Route path="hub-settings" element={<HubSettings />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </ErrorBoundary>
      </ConfirmProvider>
    </BrowserRouter>
  );
}
