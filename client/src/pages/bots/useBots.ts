/**
 * Bot 中控台的数据：工作单列表 + 名册（侧栏和总览共用，定时刷新），单个工作单（长轮询动态）。
 *
 * 改了东西的地方调 {@link announceBots}，侧栏和总览立刻重取，不用等下一次轮询。
 */
import { useCallback, useEffect, useRef, useState } from "react";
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
  const [mission, setMission] = useState<Mission | null>(null);
  const [events, setEvents] = useState<MissionEvent[]>([]);
  const [err, setErr] = useState("");
  const seq = useRef(0);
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
  }, [id]);

  useEffect(() => {
    let alive = true;
    const ctl = new AbortController();
    seq.current = 0;
    setMission(null);
    setEvents([]);
    (async () => {
      const first = await reload();
      if (!first) return;
      // 动态从头取一遍（最多几百条），之后增量
      let backoff = 1000;
      while (alive) {
        try {
          const r = await missionEvents(id, seq.current, seq.current ? 20 : 0, ctl.signal);
          if (!alive) return;
          backoff = 1000;
          if (r.events.length) {
            seq.current = r.seq;
            setEvents((old) => [...old, ...r.events].slice(-400));
            await reload();
          } else {
            seq.current = Math.max(seq.current, r.seq);
            // 没有新动态但执行中的正文在涨：只换实时尾巴，并歇一秒（正文每来一段服务端都会叫醒一次）
            setMission((m) => (m ? { ...m, live: r.live } : m));
            await new Promise((res) => setTimeout(res, 1000));
          }
          if (document.visibilityState !== "visible") await new Promise((res) => setTimeout(res, 3000));
        } catch {
          if (!alive) return;
          await new Promise((res) => setTimeout(res, backoff));
          backoff = Math.min(backoff * 2, 15000);
        }
      }
    })();
    return () => {
      alive = false;
      ctl.abort();
    };
  }, [id, reload]);

  return { mission, setMission, events, err, reload };
}
