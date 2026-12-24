import { useEffect, useRef, useState } from "react";
import { getConsoleAgent, type ConsoleAgent, type TurnTuning } from "../../../api/globalAgent";

/** 原生主脑可沿用已有偏好。外部模型、推理档位只在当前对话里生效，不写进全局设置。 */
export function useTurnTuning(sid: string, brief: ConsoleAgent | undefined, native: boolean,
                              saved: string, save: (id: string) => void) {
  const [external, setExternal] = useState({agent:"", id:""});
  const [selection, setSelection] = useState({key:"", value:""});
  const [botEffort, setBotEffort] = useState("adaptive");
  const [lookup, setLookup] = useState<{brief: ConsoleAgent; id: string; tuning?: TurnTuning}>();
  const previous = useRef(sid);
  useEffect(() => {
    if (previous.current && previous.current !== sid) {
      setExternal({agent:"", id:""});
      setSelection({key:"", value:""});
      setBotEffort("adaptive");
    }
    previous.current = sid;
  }, [sid]);
  const models = brief && !brief.per_turn_model ? brief.tuning?.models : undefined;
  const externalModels = models ? Object.keys(models) : [];
  const modelPick = native ? saved : brief?.agent === external.agent && externalModels.includes(external.id) ? external.id : "";
  const switchable = native || externalModels.length > 0;
  const nativePick = native ? modelPick : "";
  useEffect(() => {
    if (!nativePick || !brief) return;
    let active = true;
    getConsoleAgent(sid, nativePick).then(b => {
      if (active && b.agent === brief.agent) setLookup({brief, id:nativePick, tuning:b.tuning});
    }).catch(() => { if (active) setLookup({brief, id:nativePick}); });
    return () => { active = false; };
  }, [nativePick, brief, sid]);
  const tuning = !nativePick ? brief?.tuning : lookup?.brief === brief && lookup?.id === nativePick ? lookup.tuning : undefined;
  const levels = (!native && modelPick ? models?.[modelPick] : tuning?.levels) || [];
  const key = [brief?.agent, modelPick || tuning?.current].join("|");
  const effort = selection.key === key && levels.length && (selection.value === "adaptive" || levels.includes(selection.value))
    ? selection.value : "";
  const setEffort = (value: string) => setSelection({key, value});
  function setModelPick(id: string) {
    if (native) save(id);
    else setExternal({agent:brief?.agent || "", id});
  }
  return { modelPick, setModelPick, switchable, externalModels, effort, setEffort, levels,
    defaultEffort: !modelPick ? tuning?.default_effort : "", botEffort, setBotEffort, known: !!tuning };
}
