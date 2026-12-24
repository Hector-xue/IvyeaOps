import { useNavigate, useSearchParams } from "react-router-dom";
import { Segmented } from "../../../components/ds";

const storage = "ivyea-ops-store-source";
export function preferredStoreSource(params: URLSearchParams) {
  const tab = params.get("tab");
  if (params.has("panel")) return "api";
  const explicit = params.get("source");
  if (explicit === "api" || explicit === "web") return explicit;
  if (params.has("seg") || tab==="suggest")return "api";
  try {
    const last = localStorage.getItem(storage);
    if (last === "api" || last === "web") return last;
  } catch { /* 浏览器禁用存储时，仍可通过链接选择。 */ }
  return "";
}

export function rememberStoreSource(source: "api" | "web") {
  try { localStorage.setItem(storage, source); } catch { /* 无需保存账号信息。 */ }
}

export default function StoreSource({web = false}: {web?:boolean}) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  return <div className="stp-source" role="group" aria-label="店铺数据来源">
    <Segmented<"web"|"api"> value={web?"web":"api"} options={[
      {value:"web",label:"本机账号"}, {value:"api",label:"领星 API"},
    ]} onChange={source=>{
      rememberStoreSource(source);
      if ((source==="web")!==web) {
        const next=new URLSearchParams({source});
        const tab=params.get("tab");
        if(tab && ["ads","profit","inventory","promo","tickets"].includes(tab))next.set("tab",tab);
        navigate("/store?"+next);
      }
    }}/>
  </div>;
}
