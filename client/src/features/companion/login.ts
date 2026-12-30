// 登录页只恢复设备端支持的站内入口，不保存任意外链、口令或操作参数。
function route(path: string, query: URLSearchParams) {
  const ticket = query.get("opsNotice") || "";
  if (path === "/inbox" && /^\d{1,10}(?:-\d{1,10}){3}$/.test(ticket)) return "/inbox?opsNotice=" + ticket;
  if (path === "/devices" || path === "/console") {
    const q = new URLSearchParams();
    for (const key of path === "/devices" ? ["node", "task"] : ["session"]) {
      const id = query.get(key);
      if (id && /^[A-Za-z0-9_-]{1,128}$/.test(id)) q.set(key, id);
    }
    if (path === "/devices" && query.get("pair") === "1") {
      q.set("pair","1");
      if(query.get("alerts")==="1")q.set("alerts","1");
    }
    return path + (q.size ? "?" + q : "");
  }
  return /^\/(bots(?:\/[a-zA-Z0-9_-]{1,128})?|inbox|terminal)$/.test(path) ? path : "/";
}

export function companionLogin() {
  const back = route(window.location.pathname, new URLSearchParams(window.location.search));
  return back === "/" ? "/login" : "/login?workspace=" + encodeURIComponent(back);
}

export function afterLogin() {
  const [path, q] = (new URLSearchParams(window.location.search).get("workspace") || "").split("?");
  return route(path, new URLSearchParams(q));
}
