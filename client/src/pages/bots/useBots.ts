/**
 * Bot 中控台的数据：工作单列表 + 名册（侧栏和总览共用，定时刷新），单个工作单（长轮询动态）。
 *
 * 改了东西的地方调 {@link announceBots}，侧栏和总览立刻重取，不用等下一次轮询。
 */
import { useCallback, useEffect, useState } from "react";
import {
  botRoster, getMission, listMissions, missionEvents,
  type Bot, type Mission, type MissionEvent, type MissionSummary,
} from "../../api/bots";
import { errText } from "../../lib/errText";

export const BOTS_CHANGED = "ivyea:bots-changed";

export function announceBots(): void {
  window.dispatchEvent(new CustomEvent(BOTS_CHANGED));
}

export function useBotsOverview(pollMs = 6000) {
  const [missions, setMissions] = useState<MissionSummary[] | null>(null);
  const [roster, setRoster] = useState<Bot[] | null>(null);
  const [err, setErr] = useState("");
  const load = useCallback(async (fresh = false) => {
    try {
      const [ms, rs] = await Promise.all([listMissions(), botRoster(fresh)]);
      setMissions(ms);
      setRoster(rs);
      setErr("");
    } catch (e) {
      setErr(errText(e, "读不到 Bot 工作单"));
    }
  }, []);
  useEffect(() => {
    void load();
    const t = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, pollMs);
    const on = () => void load();
    window.addEventListener(BOTS_CHANGED, on);
    return () => {
      window.clearInterval(t);
      window.removeEventListener(BOTS_CHANGED, on);
    };
  }, [load, pollMs]);
  return { missions, roster, err, reload: load };
}

/**
 * 一个工作单：先取整份，之后长轮询动态（有新动态立刻回）；每来一批动态重取整份（几十 KB，够便宜，
 * 换来页面上永远是服务端的真实状态，不用在前端重放状态机）。
 */
export function useMission(id: string) {
  const [mission, setCurrent] = useState<Mission | null>(null);
  const [events, setEvents] = useState<MissionEvent[]>([]);
  const [err, setErr] = useState("");
  // 页面按工作单编号重新挂载。慢轮询和操作响应可能交错，只接受本单最新快照。
  const setMission = useCallback((next: Mission) => {
    if (next.id !== id) return;
    setCurrent(old => old && ((old.seq ?? 0) > (next.seq ?? 0)
      || (old.manager?.revision ?? 0) > (next.manager?.revision ?? 0)
      || old.updated_at > next.updated_at) ? old : next);
  }, [id]);
  const reload = useCallback(async () => {
    try {
      const m = await getMission(id);
      setMission(m);
      setErr("");
      return m;
    } catch (e) {
      setErr(errText(e, "读不到这个工作单"));
      return null;
    }
  }, [id, setMission]);

  useEffect(() => {
    const ctl = new AbortController();
    const { signal } = ctl;
    (async () => {
      let seq = 0, backoff = 1000;
      let sync = true;
      while (!signal.aborted) {
        try {
          if (sync && !await reload()) {
            if (signal.aborted) return;
            await new Promise(resolve => setTimeout(resolve, backoff));
            backoff = Math.min(15000, backoff * 2);
            continue;
          }
          if (signal.aborted) return;
          sync = false;
          const r = await missionEvents(id, seq, seq ? 20 : 0, signal);
          if (signal.aborted) return;
          if (r.events.length || r.seq > seq) {
            setEvents(old => [...old, ...r.events].slice(-400));
            seq = r.seq;
            sync = true;
          } else {
            setCurrent(m => m && (m.seq ?? 0) <= r.seq ? { ...m, live: r.live } : m);
            await new Promise(resolve => setTimeout(resolve, 1000));
          }
          backoff = 1000;
          if (document.visibilityState !== "visible") await new Promise(resolve => setTimeout(resolve, 3000));
        } catch {
          if (signal.aborted) return;
          sync = true;
          setErr("进度连接已断开，正在重新读取工作单。");
          await new Promise(resolve => setTimeout(resolve, backoff));
          backoff = Math.min(15000, backoff * 2);
        }
      }
    })();
    return () => ctl.abort();
  }, [id, reload]);

  return { mission, setMission, events, err, reload };
}
