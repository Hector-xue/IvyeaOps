import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { shopProducts, type ShopProducts } from "../../../api/dataSources";
import { Segmented } from "../../../components/ds";

const storage = "ivyea-ops-store-source";
type Source = "api" | "web";
let memory: Source | "" = "";

function rememberedSource() {
  try {
    const last = localStorage.getItem(storage);
    if (last === "api" || last === "web") return last;
  } catch { /* 浏览器禁用存储时在当前工作台内记住选择。 */ }
  return memory;
}

export function rememberStoreSource(source: Source) {
  memory = source;
  try { localStorage.setItem(storage, source); } catch { /* 无需保存账号信息。 */ }
}

// 深链只选择一次，避免后退或切回旧标签时覆盖另一个页面刚选的来源。
export function useStoreSource(enabled = true) {
  const [params, setParams] = useSearchParams();
  const value = params.get("source");
  const explicit = enabled && (value === "web" || value === "api") ? value : "";
  const panel = ["config", "browse", "audit"].includes(params.get("panel") || "");
  const source = !enabled || panel ? "api" : explicit || rememberedSource();
  const [local, setLocal] = useState<ShopProducts | null>();
  const [, setVersion] = useState(0);

  useEffect(() => {
    if (panel || !explicit) return;
    rememberStoreSource(explicit);
    const next = new URLSearchParams(params);
    next.delete("source");
    setParams(next, {replace:true});
  }, [panel, explicit, params, setParams]);

  useEffect(() => {
    function follow(event: StorageEvent) {
      if (event.key !== storage || (event.newValue !== "web" && event.newValue !== "api")) return;
      memory = event.newValue;
      setVersion(n => n + 1);
    }
    window.addEventListener("storage", follow);
    return () => window.removeEventListener("storage", follow);
  }, []);

  useEffect(() => {
    if (source) { setLocal(undefined); return; }
    let active = true;
    shopProducts().then(v => { if (active) setLocal(v); }, () => { if (active) setLocal(null); });
    return () => { active = false; };
  }, [source]);
  return {loading:!source && local === undefined, web:source ? source === "web" : !local?.api_ready,
    initial:source ? undefined : local || undefined};
}

export default function StoreSource({web = false}: {web?:boolean}) {
  const [params, setParams] = useSearchParams();
  return <div className="stp-source" role="group" aria-label="店铺数据来源">
    <Segmented<Source> value={web ? "web" : "api"} options={[
      {value:"web",label:"本机账号"}, {value:"api",label:"领星 API"},
    ]} onChange={source => {
      rememberStoreSource(source);
      if ((source === "web") !== web) {
        const next = new URLSearchParams(params);
        next.delete("panel");
        next.delete("source");
        setParams(next, {replace:true});
      }
    }}/>
  </div>;
}
