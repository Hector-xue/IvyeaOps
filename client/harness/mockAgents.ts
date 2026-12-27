// 外部智能体使用原生 fetch。只应答明确支持的调用，不向系统写 Git 身份。
// 首次使用分支通过 ?agentSetup=pending 进入。新标签页可用独立 session 重测。
const setupKey = "harness:agents:completed";
const identityKey = "harness:agents:git";
const pending = new URLSearchParams(location.search).get("agentSetup") === "pending";

export function mockAgents(url: string, init?: RequestInit): Response | undefined {
  const path = url.split("?")[0].slice("/api/agents".length);
  const method = (init?.method || "GET").toUpperCase();
  if (method === "GET") {
    switch (path) {
      case "/user/onboarding-status":
        return Response.json({success: true, hasCompletedOnboarding: !pending || sessionStorage.getItem(setupKey) === "1"});
      case "/user/git-config":
        return Response.json({success: true, gitName: null, gitEmail: null,
          ...JSON.parse(sessionStorage.getItem(identityKey) || "{}")});
      case "/projects":
        return Response.json([]);
      case "/providers/overview":
        return Response.json({success: true, data: {agents: [
          {id: "codex", name: "Codex", desc: "", installed: false, ready: false,
            version: "", account: "", model: "", problem: "离线样例，未安装", fix: "install", fix_link: ""}
        ]}});
    }
    if (/^\/providers\/(claude|codex|ivyea|hermes)\/auth\/status$/.test(path)) {
      return Response.json({success: true, data: {authenticated: false, email: null, method: null}});
    }
  }
  if (method === "POST" && path === "/user/git-config") {
    const {gitName, gitEmail} = JSON.parse(String(init?.body || "{}"));
    if (!gitName || !gitEmail) return Response.json({error: "Git name and email are required"});
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(gitEmail)) return Response.json({error: "Invalid email format"});
    sessionStorage.setItem(identityKey, JSON.stringify({gitName, gitEmail}));
    return Response.json({success: true, gitName, gitEmail});
  }
  if (method === "POST" && path === "/user/complete-onboarding") {
    sessionStorage.setItem(setupKey, "1");
    return Response.json({success: true, message: "Onboarding completed successfully"});
  }
}
