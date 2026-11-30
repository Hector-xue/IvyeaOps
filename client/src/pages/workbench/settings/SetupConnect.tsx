import { useCallback, useEffect, useState } from "react";
import { getSettings, patchSettings, type HubSettings } from "../../../api/settings";
import { errText } from "../../../lib/errText";
import ConnectionCenter from "./ConnectionCenter";

const FIRST_RUN = ["ai", "lingxing", "market"];

/**
 * 首启向导的「连接」一步：和系统配置首屏是同一套连接卡，只放最要紧的三张。
 *
 * 以前向导里另有一份「全局兜底大模型」和「Sorftime 密钥」表单，和系统配置各写一遍：
 * 措辞、默认值、测试方式都不一样，向导里填对了、到系统配置看又像没填。
 */
export default function SetupConnect() {
  const [vals, setVals] = useState<HubSettings | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    getSettings().then((r) => setVals(r.settings)).catch((e) => setErr(errText(e, "读取配置失败")));
  }, []);
  const set = useCallback(<K extends keyof HubSettings>(k: K, v: HubSettings[K]) => {
    setVals((prev) => (prev ? { ...prev, [k]: v } : prev));
  }, []);
  const save = useCallback(async (keys: (keyof HubSettings)[], current: Partial<HubSettings>) => {
    const patch: Partial<HubSettings> = {};
    for (const k of keys) (patch as Record<string, unknown>)[k] = current[k];
    await patchSettings(patch);
  }, []);
  if (err) return <div className="hs-hint" style={{ color: "var(--x-bad)" }}>{err}</div>;
  if (!vals) return <div className="skeleton line lg" />;
  return (
    <div className="hs-page setup-connect">
      <ConnectionCenter vals={vals} set={set} save={save} isAdmin only={FIRST_RUN} />
    </div>
  );
}
