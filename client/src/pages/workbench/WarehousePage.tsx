import { useSearchParams } from "react-router-dom";
import { useAuth } from "../../App";
import { MetaItem, PageHeader } from "../../components/ds";
import DataGateway from "./settings/DataGateway";
import { WarehouseHelp } from "./settings/WarehouseHelp";

export default function WarehousePage() {
  const {role} = useAuth();
  const [params] = useSearchParams();
  const admin = role === "admin";
  return <div className="dsx-enter gw-page">
    {admin ? <DataGateway standalone key={params.toString()} initialShop={params.get("type")==="lingxing_item"}
      initialReports={params.get("tab")==="reports"} initialHealth={params.get("tab")==="health"} initialConnect={params.get("tab")==="connect"} initialHelp={params.get("tab")==="help"} initialRecords={params.get("tab")==="records"}/> : <>
      <PageHeader title="本机数据仓" meta={<MetaItem>离线演示</MetaItem>}/>
      <div className="cmx gw-panel">
        <p className="gw-hint">可试用下方演示。账号授权和真实数据查询仅对管理员开放。</p>
        <WarehouseHelp/>
      </div></>}
  </div>;
}
